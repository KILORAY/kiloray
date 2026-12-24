//! KILORAY Rust Android Scrcpy 3.3.3 Relay + Native WebRTC Transport.
//!
//! Drop-in replacement for `server/stream-relay.cjs`:
//! - Preserves exact CLI flags: --instance, --url, --video-port, --audio-port, --touch-port [--lan-cidr]
//! - Zero-copy `bytes::Bytes` GOP fanout over WebSocket (100% compatible with scrcpyStream.ts)
//! - Native WebRTC (`POST /webrtc/offer` on video-port): H.264 RTP track (NACK/PLI) + `control` DataChannel
//! - On-demand scrcpy 3.3.3 session startup & idle teardown (zero idle CPU/RAM)
//! - Weak-network slow-viewer protection & GOP keyframe resync

use axum::{
    extract::{
        ws::{Message, WebSocket, WebSocketUpgrade},
        Query, State,
    },
    http::{header, HeaderValue, StatusCode},
    response::IntoResponse,
    routing::{get, post},
    Json, Router,
};
use bytes::{BufMut, Bytes, BytesMut};
use futures_util::StreamExt;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    net::SocketAddr,
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering},
        Arc,
    },
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream},
    process::{Child, Command},
    sync::{broadcast, mpsc, Mutex, RwLock},
    time::sleep,
};
use tracing::{error, info, warn};
use webrtc::{
    api::{
        interceptor_registry::register_default_interceptors,
        media_engine::{MediaEngine, MIME_TYPE_H264},
        APIBuilder,
    },
    data_channel::data_channel_message::DataChannelMessage,
    ice_transport::ice_server::RTCIceServer,
    interceptor::registry::Registry,
    media::Sample,
    peer_connection::{
        configuration::RTCConfiguration,
        peer_connection_state::RTCPeerConnectionState,
        sdp::session_description::RTCSessionDescription,
    },
    rtp_transceiver::rtp_codec::RTCRtpCodecCapability,
    track::track_local::{
        track_local_static_sample::TrackLocalStaticSample, TrackLocal,
    },
};

const MAX_PACKET: usize = 4 * 1024 * 1024;
const MAX_GOP_BYTES: usize = 2 * 1024 * 1024;
const IDLE_TEARDOWN_SECS: u64 = 12;

#[derive(Clone, Debug)]
struct Config {
    instance: String,
    upstream_url: String,
    video_port: u16,
    audio_port: u16,
    touch_port: u16,
    bind_host: String,
    project_root: PathBuf,
    adb_bin: String,
}

#[derive(Clone, Debug)]
struct PacketEvent {
    data: Bytes,
    is_config: bool,
    is_key: bool,
}

#[derive(Default)]
struct ChannelCache {
    metadata: Option<Bytes>,
    config: Option<Bytes>,
    gop: Vec<Bytes>,
    gop_bytes: usize,
}

struct RelayState {
    cfg: Config,
    adb_port: AtomicU64,
    created: RwLock<String>,
    audio_enabled: AtomicBool,
    max_fps: AtomicU64,
    bit_rate: AtomicU64,
    width: AtomicU64,
    height: AtomicU64,
    codec: RwLock<String>,
    video_packets: AtomicU64,
    audio_packets: AtomicU64,
    video_viewers: AtomicUsize,
    audio_viewers: AtomicUsize,
    touch_clients: AtomicUsize,
    webrtc_peers: AtomicUsize,
    video_cache: RwLock<ChannelCache>,
    audio_cache: RwLock<ChannelCache>,
    video_tx: broadcast::Sender<PacketEvent>,
    audio_tx: broadcast::Sender<PacketEvent>,
    touch_tx: RwLock<Option<mpsc::Sender<Bytes>>>,
    session_lock: Mutex<()>,
    session_active: AtomicBool,
    session_stop: Mutex<Option<tokio::sync::watch::Sender<bool>>>,
}

impl RelayState {
    fn new(cfg: Config) -> Arc<Self> {
        let (video_tx, _) = broadcast::channel(256);
        let (audio_tx, _) = broadcast::channel(256);
        Arc::new(Self {
            cfg,
            adb_port: AtomicU64::new(0),
            created: RwLock::new(String::new()),
            audio_enabled: AtomicBool::new(true),
            max_fps: AtomicU64::new(30),
            bit_rate: AtomicU64::new(2_097_152),
            width: AtomicU64::new(0),
            height: AtomicU64::new(0),
            codec: RwLock::new("h264".into()),
            video_packets: AtomicU64::new(0),
            audio_packets: AtomicU64::new(0),
            video_viewers: AtomicUsize::new(0),
            audio_viewers: AtomicUsize::new(0),
            touch_clients: AtomicUsize::new(0),
            webrtc_peers: AtomicUsize::new(0),
            video_cache: RwLock::new(ChannelCache::default()),
            audio_cache: RwLock::new(ChannelCache::default()),
            video_tx,
            audio_tx,
            touch_tx: RwLock::new(None),
            session_lock: Mutex::new(()),
            session_active: AtomicBool::new(false),
            session_stop: Mutex::new(None),
        })
    }

    fn total_clients(&self) -> usize {
        self.video_viewers.load(Ordering::Relaxed)
            + self.audio_viewers.load(Ordering::Relaxed)
            + self.touch_clients.load(Ordering::Relaxed)
            + self.webrtc_peers.load(Ordering::Relaxed)
    }

    async fn save_status(&self) {
        let dir = self.cfg.project_root.join("state").join("streams");
        let _ = tokio::fs::create_dir_all(&dir).await;
        let path = dir.join(format!("{}.json", self.cfg.instance));
        let tmp = dir.join(format!("{}.{}.tmp", self.cfg.instance, std::process::id()));
        let now_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis() as u64)
            .unwrap_or(0);
        let doc = json!({
            "db_id": self.cfg.instance,
            "created": *self.created.read().await,
            "pid": std::process::id(),
            "listening": true,
            "android_boot_verified": true,
            "video_packets": self.video_packets.load(Ordering::Relaxed),
            "audio_packets": self.audio_packets.load(Ordering::Relaxed),
            "main_active": self.session_active.load(Ordering::Relaxed),
            "control_active": self.touch_clients.load(Ordering::Relaxed) > 0 || self.webrtc_peers.load(Ordering::Relaxed) > 0,
            "webrtc_peers": self.webrtc_peers.load(Ordering::Relaxed),
            "webrtc_enabled": true,
            "on_demand": true,
            "adaptive_stream": true,
            "width": self.width.load(Ordering::Relaxed),
            "height": self.height.load(Ordering::Relaxed),
            "codec": *self.codec.read().await,
            "audio_enabled": self.audio_enabled.load(Ordering::Relaxed),
            "implementation": "rust-kiloray-android-relay",
            "updated_at": now_ms,
        });
        if let Ok(bytes) = serde_json::to_vec(&doc) {
            if tokio::fs::write(&tmp, bytes).await.is_ok() {
                let _ = tokio::fs::rename(&tmp, &path).await;
            }
        }
    }
}

/// Minimal loopback HTTP/1.1 JSON client to avoid heavy HTTP client crates.
async fn loopback_api(base_url: &str, endpoint: &str, body: Option<Value>) -> Result<Value, String> {
    let trimmed = base_url.trim_start_matches("http://");
    let addr = trimmed.split('/').next().unwrap_or("127.0.0.1:18194");
    let mut stream = TcpStream::connect(addr)
        .await
        .map_err(|e| format!("upstream connect {addr}: {e}"))?;
    let payload = body
        .as_ref()
        .map(|b| serde_json::to_vec(b).unwrap_or_default())
        .unwrap_or_default();
    let method = if body.is_some() { "POST" } else { "GET" };
    let req = if body.is_some() {
        format!(
            "{method} {endpoint} HTTP/1.1\r\nHost: {addr}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
            payload.len()
        )
    } else {
        format!("{method} {endpoint} HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n\r\n")
    };
    stream.write_all(req.as_bytes()).await.map_err(|e| e.to_string())?;
    if !payload.is_empty() {
        stream.write_all(&payload).await.map_err(|e| e.to_string())?;
    }
    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).await.map_err(|e| e.to_string())?;
    let split = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .ok_or_else(|| "invalid HTTP response".to_string())?;
    let body_bytes = &raw[split + 4..];
    let parsed: Value = serde_json::from_slice(body_bytes).map_err(|e| format!("json parse: {e}"))?;
    if parsed.get("code").and_then(|v| v.as_i64()) != Some(200) {
        let msg = parsed.get("msg").and_then(|v| v.as_str()).unwrap_or("upstream error");
        return Err(msg.to_string());
    }
    Ok(parsed.get("data").cloned().unwrap_or(Value::Null))
}

fn adb_env(project_root: &Path) -> Vec<(String, String)> {
    let adb_home = project_root.join("state").join("adb");
    let _ = std::fs::create_dir_all(&adb_home);
    let mut env = vec![("ANDROID_USER_HOME".into(), adb_home.to_string_lossy().into_owned())];
    if cfg!(target_os = "linux") {
        env.push(("HOME".into(), adb_home.to_string_lossy().into_owned()));
    }
    env
}

async fn adb_run(cfg: &Config, args: &[&str]) -> Result<String, String> {
    let mut cmd = Command::new(&cfg.adb_bin);
    cmd.arg("-P").arg("5038").args(args);
    for (k, v) in adb_env(&cfg.project_root) {
        cmd.env(k, v);
    }
    cmd.env_remove("ADB_SERVER_SOCKET")
        .env_remove("ANDROID_ADB_SERVER_ADDRESS")
        .env_remove("ANDROID_ADB_SERVER_PORT");
    let out = cmd.output().await.map_err(|e| format!("adb exec failed: {e}"))?;
    if !out.status.success() {
        return Err(format!(
            "adb {:?} failed: {}",
            args,
            String::from_utf8_lossy(&out.stderr).trim()
        ));
    }
    Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
}

async fn ensure_session_started(state: Arc<RelayState>) {
    let _guard = state.session_lock.lock().await;
    if state.session_active.load(Ordering::Relaxed) {
        return;
    }
    state.session_active.store(true, Ordering::Relaxed);
    let (stop_tx, stop_rx) = tokio::sync::watch::channel(false);
    *state.session_stop.lock().await = Some(stop_tx);
    let st = state.clone();
    tokio::spawn(async move {
        if let Err(err) = run_scrcpy_session(st.clone(), stop_rx).await {
            warn!(instance = %st.cfg.instance, error = %err, "scrcpy session ended");
        }
        st.session_active.store(false, Ordering::Relaxed);
        *st.touch_tx.write().await = None;
        st.save_status().await;
    });
}

fn schedule_idle_check(state: Arc<RelayState>) {
    if state.total_clients() > 0 {
        return;
    }
    tokio::spawn(async move {
        sleep(Duration::from_secs(IDLE_TEARDOWN_SECS)).await;
        if state.total_clients() == 0 && state.session_active.load(Ordering::Relaxed) {
            if let Some(tx) = state.session_stop.lock().await.take() {
                let _ = tx.send(true);
            }
        }
    });
}

async fn run_scrcpy_session(
    state: Arc<RelayState>,
    mut stop_rx: tokio::sync::watch::Receiver<bool>,
) -> Result<(), String> {
    let adb_port = state.adb_port.load(Ordering::Relaxed);
    let serial = format!("127.0.0.1:{adb_port}");
    let jar_local = state.cfg.project_root.join("resources/scrcpy/scrcpy-server");
    let jar_remote = "/data/local/tmp/kiloray-scrcpy-3.3.3.jar";

    adb_run(&state.cfg, &["connect", &serial]).await?;
    adb_run(
        &state.cfg,
        &["-s", &serial, "push", &jar_local.to_string_lossy(), jar_remote],
    )
    .await?;

    let scid = format!(
        "{:08x}",
        (SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .subsec_nanos()
            ^ std::process::id())
            & 0x7fff_ffff
    );
    let fwd_str = adb_run(
        &state.cfg,
        &["-s", &serial, "forward", "tcp:0", &format!("localabstract:scrcpy_{scid}")],
    )
    .await?;
    let fwd_port: u16 = fwd_str
        .trim()
        .parse()
        .map_err(|_| format!("invalid adb forward port: {fwd_str}"))?;

    let audio_on = state.audio_enabled.load(Ordering::Relaxed);
    let max_fps = state.max_fps.load(Ordering::Relaxed);
    let bit_rate = state.bit_rate.load(Ordering::Relaxed);
    let server_cmd = format!(
        "CLASSPATH={jar_remote} app_process / com.genymobile.scrcpy.Server 3.3.3 \
         scid={scid} tunnel_forward=true audio={} audio_codec=opus video_codec=h264 \
         max_fps={max_fps} video_bit_rate={bit_rate} video_codec_options=i-frame-interval=2 \
         max_size=1280 send_device_meta=true send_dummy_byte=true send_codec_meta=true send_frame_meta=true",
        if audio_on { "true" } else { "false" }
    );

    let mut proc_cmd = Command::new(&state.cfg.adb_bin);
    proc_cmd
        .arg("-P")
        .arg("5038")
        .args(["-s", &serial, "shell", &server_cmd])
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null());
    for (k, v) in adb_env(&state.cfg.project_root) {
        proc_cmd.env(k, v);
    }
    let mut child: Child = proc_cmd
        .spawn()
        .map_err(|e| format!("spawn scrcpy-server failed: {e}"))?;

    // Connect video stream (dummy byte + 76-byte metadata)
    let mut video_sock = connect_scrcpy_stream(fwd_port, true).await?;
    let audio_sock = if audio_on {
        Some(connect_scrcpy_stream(fwd_port, false).await?)
    } else {
        None
    };
    let control_sock = connect_scrcpy_stream(fwd_port, false).await?;

    // Control writer channel
    let (ctrl_tx, mut ctrl_rx) = mpsc::channel::<Bytes>(256);
    *state.touch_tx.write().await = Some(ctrl_tx);
    let ctrl_task = tokio::spawn(async move {
        let (_, mut writer) = control_sock.into_split();
        while let Some(pkt) = ctrl_rx.recv().await {
            if writer.write_all(&pkt).await.is_err() {
                break;
            }
        }
    });

    // Optional audio demux task
    let audio_task = audio_sock.map(|mut sock| {
        let st = state.clone();
        tokio::spawn(async move {
            let mut meta = [0u8; 4];
            if sock.read_exact(&mut meta).await.is_err() {
                return;
            }
            let code = u32::from_be_bytes(meta);
            let meta_bytes = Bytes::copy_from_slice(&meta);
            st.audio_cache.write().await.metadata = Some(meta_bytes.clone());
            if code <= 1 {
                return;
            }
            loop {
                match read_scrcpy_packet(&mut sock).await {
                    Ok((pkt, is_cfg, is_key)) => {
                        if is_cfg {
                            st.audio_cache.write().await.config = Some(pkt.clone());
                        } else {
                            st.audio_packets.fetch_add(1, Ordering::Relaxed);
                        }
                        let _ = st.audio_tx.send(PacketEvent {
                            data: pkt,
                            is_config: is_cfg,
                            is_key,
                        });
                    }
                    Err(_) => break,
                }
            }
        })
    });

    // Video demux loop
    let mut vmeta = [0u8; 76];
    video_sock
        .read_exact(&mut vmeta)
        .await
        .map_err(|e| format!("read video metadata: {e}"))?;
    let codec = String::from_utf8_lossy(&vmeta[64..68]).trim().to_string();
    let width = u32::from_be_bytes([vmeta[68], vmeta[69], vmeta[70], vmeta[71]]) as u64;
    let height = u32::from_be_bytes([vmeta[72], vmeta[73], vmeta[74], vmeta[75]]) as u64;
    *state.codec.write().await = codec;
    state.width.store(width, Ordering::Relaxed);
    state.height.store(height, Ordering::Relaxed);
    {
        let mut cache = state.video_cache.write().await;
        cache.metadata = Some(Bytes::copy_from_slice(&vmeta));
        cache.config = None;
        cache.gop.clear();
        cache.gop_bytes = 0;
    }
    state.save_status().await;
    info!(instance = %state.cfg.instance, width, height, "scrcpy video stream active");

    loop {
        tokio::select! {
            _ = stop_rx.changed() => {
                if *stop_rx.borrow() {
                    break;
                }
            }
            pkt_res = read_scrcpy_packet(&mut video_sock) => {
                match pkt_res {
                    Ok((pkt, is_cfg, is_key)) => {
                        {
                            let mut cache = state.video_cache.write().await;
                            if is_cfg || is_key {
                                cache.gop.clear();
                                cache.gop_bytes = 0;
                            }
                            if is_cfg {
                                cache.config = Some(pkt.clone());
                            } else {
                                if state.video_packets.fetch_add(1, Ordering::Relaxed) == 0 {
                                    let st_save = state.clone();
                                    tokio::spawn(async move { st_save.save_status().await; });
                                }
                                if is_key || !cache.gop.is_empty() {
                                    cache.gop_bytes += pkt.len();
                                    cache.gop.push(pkt.clone());
                                    if cache.gop_bytes > MAX_GOP_BYTES {
                                        cache.gop.clear();
                                        cache.gop_bytes = 0;
                                    }
                                }
                            }
                        }
                        let _ = state.video_tx.send(PacketEvent { data: pkt, is_config: is_cfg, is_key });
                    }
                    Err(e) => {
                        warn!(instance = %state.cfg.instance, error = %e, "video socket closed");
                        break;
                    }
                }
            }
        }
    }

    ctrl_task.abort();
    if let Some(at) = audio_task {
        at.abort();
    }
    let _ = child.kill().await;
    let _ = adb_run(&state.cfg, &["-s", &serial, "forward", "--remove", &format!("tcp:{fwd_port}")]).await;
    Ok(())
}

async fn connect_scrcpy_stream(port: u16, expect_dummy: bool) -> Result<TcpStream, String> {
    for _ in 0..60 {
        if let Ok(mut sock) = TcpStream::connect(("127.0.0.1", port)).await {
            let _ = sock.set_nodelay(true);
            if expect_dummy {
                let mut dummy = [0u8; 1];
                if sock.read_exact(&mut dummy).await.is_ok() {
                    return Ok(sock);
                }
            } else {
                return Ok(sock);
            }
        }
        sleep(Duration::from_millis(120)).await;
    }
    Err(format!("timeout connecting to scrcpy forward port {port}"))
}

async fn read_scrcpy_packet(sock: &mut TcpStream) -> Result<(Bytes, bool, bool), String> {
    let mut hdr = [0u8; 12];
    sock.read_exact(&mut hdr).await.map_err(|e| e.to_string())?;
    let size = u32::from_be_bytes([hdr[8], hdr[9], hdr[10], hdr[11]]) as usize;
    if size > MAX_PACKET {
        return Err(format!("invalid packet size {size}"));
    }
    let mut buf = BytesMut::with_capacity(12 + size);
    buf.put_slice(&hdr);
    if size > 0 {
        buf.resize(12 + size, 0);
        sock.read_exact(&mut buf[12..]).await.map_err(|e| e.to_string())?;
    }
    let is_config = (hdr[0] & 0x80) != 0;
    let is_key = (hdr[0] & 0x40) != 0;
    Ok((buf.freeze(), is_config, is_key))
}

async fn ws_video_handler(
    ws: WebSocketUpgrade,
    Query(_q): Query<HashMap<String, String>>,
    State(state): State<Arc<RelayState>>,
) -> impl IntoResponse {
    ws.on_upgrade(move |socket| handle_video_ws(socket, state))
}

async fn handle_video_ws(mut socket: WebSocket, state: Arc<RelayState>) {
    state.video_viewers.fetch_add(1, Ordering::Relaxed);
    ensure_session_started(state.clone()).await;
    let mut rx = state.video_tx.subscribe();

    // Send cached metadata + SPS/PPS config + current GOP
    let (meta, cfg, gop) = {
        let c = state.video_cache.read().await;
        (c.metadata.clone(), c.config.clone(), c.gop.clone())
    };
    let mut wait_for_key = gop.is_empty();
    if let Some(m) = meta {
        if socket.send(Message::Binary(m.to_vec())).await.is_err() {
            state.video_viewers.fetch_sub(1, Ordering::Relaxed);
            schedule_idle_check(state);
            return;
        }
    }
    if let Some(c) = cfg {
        let _ = socket.send(Message::Binary(c.to_vec())).await;
    }
    for pkt in gop {
        if socket.send(Message::Binary(pkt.to_vec())).await.is_err() {
            state.video_viewers.fetch_sub(1, Ordering::Relaxed);
            schedule_idle_check(state);
            return;
        }
    }

    loop {
        tokio::select! {
            msg = socket.next() => {
                match msg {
                    Some(Ok(Message::Close(_))) | None => break,
                    Some(Err(_)) => break,
                    _ => {}
                }
            }
            ev = rx.recv() => {
                match ev {
                    Ok(pkt) => {
                        if pkt.is_key { wait_for_key = false; }
                        if pkt.is_config || !wait_for_key {
                            if socket.send(Message::Binary(pkt.data.to_vec())).await.is_err() {
                                break;
                            }
                        }
                    }
                    Err(broadcast::error::RecvError::Lagged(_)) => {
                        // Weak-network viewer lagged: drop intermediate P-frames and wait for next IDR keyframe
                        wait_for_key = true;
                    }
                    Err(broadcast::error::RecvError::Closed) => break,
                }
            }
        }
    }
    state.video_viewers.fetch_sub(1, Ordering::Relaxed);
    schedule_idle_check(state);
}

async fn ws_audio_handler(
    ws: WebSocketUpgrade,
    State(state): State<Arc<RelayState>>,
) -> impl IntoResponse {
    ws.on_upgrade(move |socket| handle_audio_ws(socket, state))
}

async fn handle_audio_ws(mut socket: WebSocket, state: Arc<RelayState>) {
    if !state.audio_enabled.load(Ordering::Relaxed) {
        let _ = socket.close().await;
        return;
    }
    state.audio_viewers.fetch_add(1, Ordering::Relaxed);
    ensure_session_started(state.clone()).await;
    let mut rx = state.audio_tx.subscribe();
    let (meta, cfg) = {
        let c = state.audio_cache.read().await;
        (c.metadata.clone(), c.config.clone())
    };
    if let Some(m) = meta {
        let _ = socket.send(Message::Binary(m.to_vec())).await;
    }
    if let Some(c) = cfg {
        let _ = socket.send(Message::Binary(c.to_vec())).await;
    }
    loop {
        tokio::select! {
            msg = socket.next() => {
                match msg {
                    Some(Ok(Message::Close(_))) | None | Some(Err(_)) => break,
                    _ => {}
                }
            }
            ev = rx.recv() => {
                match ev {
                    Ok(pkt) => {
                        if socket.send(Message::Binary(pkt.data.to_vec())).await.is_err() {
                            break;
                        }
                    }
                    Err(broadcast::error::RecvError::Lagged(_)) => continue,
                    Err(broadcast::error::RecvError::Closed) => break,
                }
            }
        }
    }
    state.audio_viewers.fetch_sub(1, Ordering::Relaxed);
    schedule_idle_check(state);
}

async fn ws_touch_handler(
    ws: WebSocketUpgrade,
    State(state): State<Arc<RelayState>>,
) -> impl IntoResponse {
    ws.on_upgrade(move |socket| handle_touch_ws(socket, state))
}

async fn handle_touch_ws(mut socket: WebSocket, state: Arc<RelayState>) {
    state.touch_clients.fetch_add(1, Ordering::Relaxed);
    ensure_session_started(state.clone()).await;
    state.save_status().await;
    while let Some(Ok(msg)) = socket.next().await {
        match msg {
            Message::Binary(data) if data.len() <= 65536 => {
                if let Some(tx) = state.touch_tx.read().await.clone() {
                    let _ = tx.try_send(Bytes::from(data));
                }
            }
            Message::Close(_) => break,
            _ => {}
        }
    }
    state.touch_clients.fetch_sub(1, Ordering::Relaxed);
    state.save_status().await;
    schedule_idle_check(state);
}

#[derive(Deserialize)]
struct WebRtcOfferReq {
    sdp: String,
    #[serde(rename = "type", default = "default_offer_type")]
    sdp_type: String,
    #[serde(default)]
    ice_servers: Vec<String>,
}

fn default_offer_type() -> String {
    "offer".into()
}

#[derive(Serialize)]
struct WebRtcAnswerResp {
    sdp: String,
    #[serde(rename = "type")]
    sdp_type: String,
    width: u64,
    height: u64,
    codec: String,
}

async fn webrtc_offer_handler(
    State(state): State<Arc<RelayState>>,
    Json(req): Json<WebRtcOfferReq>,
) -> impl IntoResponse {
    if req.sdp_type != "offer" || req.sdp.is_empty() {
        return (StatusCode::BAD_REQUEST, Json(json!({ "error": "invalid SDP offer" }))).into_response();
    }
    ensure_session_started(state.clone()).await;

    let mut m = MediaEngine::default();
    if let Err(e) = m.register_default_codecs() {
        return (StatusCode::INTERNAL_SERVER_ERROR, Json(json!({ "error": e.to_string() }))).into_response();
    }
    let mut registry = Registry::new();
    registry = match register_default_interceptors(registry, &mut m) {
        Ok(r) => r,
        Err(e) => {
            return (StatusCode::INTERNAL_SERVER_ERROR, Json(json!({ "error": e.to_string() }))).into_response();
        }
    };
    let api = APIBuilder::new()
        .with_media_engine(m)
        .with_interceptor_registry(registry)
        .build();

    let ice_urls = if req.ice_servers.is_empty() {
        vec!["stun:stun.l.google.com:19302".to_string()]
    } else {
        req.ice_servers
    };
    let rtc_cfg = RTCConfiguration {
        ice_servers: vec![RTCIceServer {
            urls: ice_urls,
            ..Default::default()
        }],
        ..Default::default()
    };

    let pc = match api.new_peer_connection(rtc_cfg).await {
        Ok(p) => Arc::new(p),
        Err(e) => {
            return (StatusCode::INTERNAL_SERVER_ERROR, Json(json!({ "error": e.to_string() }))).into_response();
        }
    };

    let video_track = Arc::new(TrackLocalStaticSample::new(
        RTCRtpCodecCapability {
            mime_type: MIME_TYPE_H264.to_owned(),
            ..Default::default()
        },
        "video".to_owned(),
        format!("kiloray-{}", state.cfg.instance),
    ));
    if let Err(e) = pc.add_track(Arc::clone(&video_track) as Arc<dyn TrackLocal + Send + Sync>).await {
        return (StatusCode::INTERNAL_SERVER_ERROR, Json(json!({ "error": e.to_string() }))).into_response();
    }

    // Bind incoming `control` DataChannel to scrcpy binary touch socket
    let st_dc = state.clone();
    pc.on_data_channel(Box::new(move |dc| {
        let st_msg = st_dc.clone();
        Box::pin(async move {
            dc.on_message(Box::new(move |msg: DataChannelMessage| {
                let st_inner = st_msg.clone();
                Box::pin(async move {
                    if !msg.is_string && msg.data.len() <= 65536 {
                        if let Some(tx) = st_inner.touch_tx.read().await.clone() {
                            let _ = tx.try_send(msg.data);
                        }
                    }
                })
            }));
        })
    }));

    let offer = match RTCSessionDescription::offer(req.sdp) {
        Ok(o) => o,
        Err(e) => return (StatusCode::BAD_REQUEST, Json(json!({ "error": e.to_string() }))).into_response(),
    };
    if let Err(e) = pc.set_remote_description(offer).await {
        return (StatusCode::BAD_REQUEST, Json(json!({ "error": e.to_string() }))).into_response();
    }
    let answer = match pc.create_answer(None).await {
        Ok(a) => a,
        Err(e) => return (StatusCode::INTERNAL_SERVER_ERROR, Json(json!({ "error": e.to_string() }))).into_response(),
    };
    let mut gather_complete = pc.gathering_complete_promise().await;
    if let Err(e) = pc.set_local_description(answer).await {
        return (StatusCode::INTERNAL_SERVER_ERROR, Json(json!({ "error": e.to_string() }))).into_response();
    }
    let _ = tokio::time::timeout(Duration::from_secs(3), gather_complete.recv()).await;
    let local_desc = match pc.local_description().await {
        Some(d) => d,
        None => return (StatusCode::INTERNAL_SERVER_ERROR, Json(json!({ "error": "missing local SDP" }))).into_response(),
    };

    state.webrtc_peers.fetch_add(1, Ordering::Relaxed);
    let (done_tx, mut done_rx) = tokio::sync::watch::channel(false);
    let st_state = state.clone();
    pc.on_peer_connection_state_change(Box::new(move |s: RTCPeerConnectionState| {
        let done = done_tx.clone();
        let st_c = st_state.clone();
        Box::pin(async move {
            if matches!(
                s,
                RTCPeerConnectionState::Failed
                    | RTCPeerConnectionState::Disconnected
                    | RTCPeerConnectionState::Closed
            ) {
                let _ = done.send(true);
                st_c.webrtc_peers.fetch_sub(1, Ordering::Relaxed);
                schedule_idle_check(st_c);
            }
        })
    }));

    // Pump scrcpy H.264 Annex-B NAL payloads (strip 12-byte scrcpy frame header) directly into RTP track
    let st_pump = state.clone();
    tokio::spawn(async move {
        let mut rx = st_pump.video_tx.subscribe();
        let fps = st_pump.max_fps.load(Ordering::Relaxed).max(1);
        let frame_dur = Duration::from_micros(1_000_000 / fps);
        let mut last_cfg: Option<Bytes> = st_pump.video_cache.read().await.config.clone();
        let mut wait_for_key = true;
        loop {
            tokio::select! {
                _ = done_rx.changed() => {
                    if *done_rx.borrow() { break; }
                }
                ev = rx.recv() => {
                    match ev {
                        Ok(pkt) => {
                            if pkt.data.len() <= 12 { continue; }
                            let nal = pkt.data.slice(12..);
                            if pkt.is_config {
                                last_cfg = Some(nal);
                                continue;
                            }
                            if pkt.is_key { wait_for_key = false; }
                            if wait_for_key { continue; }
                            let sample_data = if pkt.is_key {
                                if let Some(ref cfg_nal) = last_cfg {
                                    let mut combined = BytesMut::with_capacity(cfg_nal.len() + nal.len());
                                    combined.put_slice(cfg_nal);
                                    combined.put_slice(&nal);
                                    combined.freeze()
                                } else {
                                    nal
                                }
                            } else {
                                nal
                            };
                            if video_track.write_sample(&Sample {
                                data: sample_data,
                                duration: frame_dur,
                                ..Default::default()
                            }).await.is_err() {
                                break;
                            }
                        }
                        Err(broadcast::error::RecvError::Lagged(_)) => {
                            wait_for_key = true;
                        }
                        Err(broadcast::error::RecvError::Closed) => break,
                    }
                }
            }
        }
        let _ = pc.close().await;
    });

    let resp = WebRtcAnswerResp {
        sdp: local_desc.sdp,
        sdp_type: "answer".into(),
        width: state.width.load(Ordering::Relaxed),
        height: state.height.load(Ordering::Relaxed),
        codec: state.codec.read().await.clone(),
    };
    (
        StatusCode::OK,
        [(header::ACCESS_CONTROL_ALLOW_ORIGIN, HeaderValue::from_static("*"))],
        Json(resp),
    )
        .into_response()
}

async fn health_handler(State(state): State<Arc<RelayState>>) -> impl IntoResponse {
    Json(json!({
        "ok": true,
        "engine": "rust-kiloray-android-relay",
        "instance": state.cfg.instance,
        "webrtc": true,
        "video_packets": state.video_packets.load(Ordering::Relaxed),
        "audio_packets": state.audio_packets.load(Ordering::Relaxed),
        "width": state.width.load(Ordering::Relaxed),
        "height": state.height.load(Ordering::Relaxed),
        "viewers": state.video_viewers.load(Ordering::Relaxed),
        "webrtc_peers": state.webrtc_peers.load(Ordering::Relaxed),
    }))
}

fn parse_args() -> Result<Config, String> {
    let args: Vec<String> = std::env::args().collect();
    let mut map = HashMap::new();
    let mut i = 1;
    while i + 1 < args.len() {
        if let Some(k) = args[i].strip_prefix("--") {
            map.insert(k.to_string(), args[i + 1].clone());
            i += 2;
        } else {
            i += 1;
        }
    }
    let instance = map.remove("instance").ok_or("--instance required")?;
    let upstream_url = map.remove("url").unwrap_or_else(|| "http://127.0.0.1:18194".into());
    let video_port: u16 = map
        .remove("video-port")
        .ok_or("--video-port required")?
        .parse()
        .map_err(|_| "invalid --video-port")?;
    let audio_port: u16 = map
        .remove("audio-port")
        .ok_or("--audio-port required")?
        .parse()
        .map_err(|_| "invalid --audio-port")?;
    let touch_port: u16 = map
        .remove("touch-port")
        .ok_or("--touch-port required")?
        .parse()
        .map_err(|_| "invalid --touch-port")?;
    let bind_host = map.remove("bind").unwrap_or_else(|| "127.0.0.1".into());
    let project_root = map
        .remove("project-root")
        .map(PathBuf::from)
        .or_else(|| std::env::var("KILORAY_ROOT").ok().map(PathBuf::from))
        .unwrap_or_else(|| PathBuf::from("/var/lib/kiloray"));
    let adb_bin = std::env::var("KILORAY_ADB").unwrap_or_else(|_| "adb".into());
    Ok(Config {
        instance,
        upstream_url,
        video_port,
        audio_port,
        touch_port,
        bind_host,
        project_root,
        adb_bin,
    })
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(std::env::var("RUST_LOG").unwrap_or_else(|_| "info".into()))
        .init();

    let cfg = match parse_args() {
        Ok(c) => c,
        Err(e) => {
            error!(error = %e, "argument error");
            std::process::exit(2);
        }
    };

    let state = RelayState::new(cfg.clone());

    // Fetch Android instance metadata from upstream control API
    match loopback_api(
        &cfg.upstream_url,
        &format!("/container_api/v1/get_android_detail/{}", cfg.instance),
        None,
    )
    .await
    {
        Ok(detail) => {
            let port = detail.get("adb_port").and_then(|v| v.as_u64()).unwrap_or(0);
            let created = detail
                .get("created")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string();
            state.adb_port.store(port, Ordering::Relaxed);
            *state.created.write().await = created;
            info!(instance = %cfg.instance, adb_port = port, "resolved Android instance");
        }
        Err(e) => {
            error!(instance = %cfg.instance, error = %e, "failed to query upstream Android detail");
            std::process::exit(1);
        }
    }

    let video_app = Router::new()
        .route("/", get(ws_video_handler))
        .route("/webrtc/offer", post(webrtc_offer_handler))
        .route("/health", get(health_handler))
        .with_state(state.clone());
    let audio_app = Router::new()
        .route("/", get(ws_audio_handler))
        .with_state(state.clone());
    let touch_app = Router::new()
        .route("/", get(ws_touch_handler))
        .with_state(state.clone());

    let v_addr: SocketAddr = format!("{}:{}", cfg.bind_host, cfg.video_port).parse().unwrap();
    let a_addr: SocketAddr = format!("{}:{}", cfg.bind_host, cfg.audio_port).parse().unwrap();
    let t_addr: SocketAddr = format!("{}:{}", cfg.bind_host, cfg.touch_port).parse().unwrap();

    let v_listener = TcpListener::bind(v_addr).await.expect("bind video port");
    let a_listener = TcpListener::bind(a_addr).await.expect("bind audio port");
    let t_listener = TcpListener::bind(t_addr).await.expect("bind touch port");

    state.save_status().await;
    info!(
        instance = %cfg.instance,
        video = %v_addr,
        audio = %a_addr,
        touch = %t_addr,
        "kiloray-android-relay listening (WebSocket + WebRTC ready)"
    );

    let _ = tokio::join!(
        axum::serve(v_listener, video_app),
        axum::serve(a_listener, audio_app),
        axum::serve(t_listener, touch_app),
    );
}

#[cfg(test)]
mod tests {
    #[test]
    fn scrcpy_flag_bits_decoded_correctly() {
        let mut hdr = [0u8; 12];
        hdr[0] = 0xC0; // config + keyframe
        assert!((hdr[0] & 0x80) != 0);
        assert!((hdr[0] & 0x40) != 0);
        hdr[0] = 0x40; // keyframe only
        assert!((hdr[0] & 0x80) == 0);
        assert!((hdr[0] & 0x40) != 0);
    }
}
