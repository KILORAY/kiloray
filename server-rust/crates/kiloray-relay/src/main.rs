use axum::{
    extract::{
        ws::{Message, WebSocket, WebSocketUpgrade},
        Query, State,
    },
    http::{header, StatusCode},
    response::{IntoResponse, Response},
    routing::get,
    Json, Router,
};
use bytes::{BufMut, Bytes, BytesMut};
use futures_util::{SinkExt, StreamExt};
use serde::{Deserialize, Serialize};
use std::{
    collections::HashMap,
    net::SocketAddr,
    process::Stdio,
    sync::{
        atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering},
        Arc,
    },
    time::{Duration, Instant},
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream},
    process::{Child, Command},
    sync::{mpsc, Mutex, RwLock},
};
use tracing::{info, warn};

const FRAME_MAGIC: u32 = 0x4246_4449;
const TOUCH_MAGIC: u32 = 0x4354_4449;
const KEY_MAGIC: u32 = 0x594B_4449;
const MAX_FRAME_BYTES: usize = 64 * 1024 * 1024;
const VIEWER_QUEUE_CAP: usize = 12;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
enum HwEncoder {
    Rkmpp,
    Vaapi,
    Nvenc,
    Libx264,
}

impl HwEncoder {
    fn as_str(self) -> &'static str {
        match self {
            HwEncoder::Rkmpp => "h264_rkmpp",
            HwEncoder::Vaapi => "h264_vaapi",
            HwEncoder::Nvenc => "h264_nvenc",
            HwEncoder::Libx264 => "libx264",
        }
    }
}

fn detect_encoder(pref: &str) -> HwEncoder {
    let p = pref.trim().to_ascii_lowercase();
    if p == "rkmpp" || p == "h264_rkmpp" {
        return HwEncoder::Rkmpp;
    }
    if p == "vaapi" || p == "h264_vaapi" {
        return HwEncoder::Vaapi;
    }
    if p == "nvenc" || p == "h264_nvenc" {
        return HwEncoder::Nvenc;
    }
    if p == "x264" || p == "libx264" || p == "sw" {
        return HwEncoder::Libx264;
    }
    let out = std::process::Command::new("ffmpeg")
        .args(["-hide_banner", "-encoders"])
        .output()
        .ok()
        .map(|o| String::from_utf8_lossy(&o.stdout).into_owned())
        .unwrap_or_default();
    if std::path::Path::new("/dev/mpp_service").exists() && out.contains("h264_rkmpp") {
        return HwEncoder::Rkmpp;
    }
    if std::path::Path::new("/dev/dri/renderD128").exists() && out.contains("h264_vaapi") {
        return HwEncoder::Vaapi;
    }
    if std::path::Path::new("/dev/nvidia0").exists() && out.contains("h264_nvenc") {
        return HwEncoder::Nvenc;
    }
    HwEncoder::Libx264
}

#[derive(Clone, Debug)]
struct RelayConfig {
    instance_id: String,
    panel_host: String,
    panel_port: u16,
    ws_host: String,
    ws_port: u16,
    out_width: u32,
    fps: u32,
    bitrate_kbps: u32,
    encoder: HwEncoder,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
enum NetProfile {
    Normal,
    Weak,
    UltraWeak,
}

impl NetProfile {
    fn params(self, base_fps: u32, base_kbps: u32) -> (u32, u32) {
        match self {
            NetProfile::Normal => (base_fps, base_kbps),
            NetProfile::Weak => (base_fps.min(12), base_kbps.min(420)),
            NetProfile::UltraWeak => (base_fps.min(8), base_kbps.min(220)),
        }
    }
}

struct ViewerHandle {
    tx: mpsc::Sender<ViewerMsg>,
    needs_key: AtomicBool,
}

#[derive(Clone)]
enum ViewerMsg {
    Video(Bytes),
    Meta(String),
}

struct FrameSlot {
    rgba: Bytes,
    width: u32,
    height: u32,
    seq: u64,
}

struct SnapCache {
    jpeg: Bytes,
    seq: u64,
    at: Instant,
}

struct EncoderState {
    child: Option<Child>,
    stdin: Option<tokio::process::ChildStdin>,
    profile: NetProfile,
    fps: u32,
    bitrate_kbps: u32,
    last_drop: Option<Instant>,
    drop_count: u32,
    sps: Option<Bytes>,
    pps: Option<Bytes>,
    gop: Vec<Bytes>,
    gop_bytes: usize,
}

impl EncoderState {
    fn new(fps: u32, bitrate_kbps: u32) -> Self {
        Self {
            child: None,
            stdin: None,
            profile: NetProfile::Normal,
            fps,
            bitrate_kbps,
            last_drop: None,
            drop_count: 0,
            sps: None,
            pps: None,
            gop: Vec::new(),
            gop_bytes: 0,
        }
    }
}

struct RelayState {
    cfg: RelayConfig,
    connected: AtomicBool,
    ready: AtomicBool,
    width: AtomicU32,
    height: AtomicU32,
    frame_seq: AtomicU64,
    latest_frame: RwLock<Option<FrameSlot>>,
    snap_cache: Mutex<Option<SnapCache>>,
    panel_tx: Mutex<Option<mpsc::Sender<Bytes>>>,
    viewers: RwLock<HashMap<u64, Arc<ViewerHandle>>>,
    next_viewer_id: AtomicU64,
    encoder: Mutex<EncoderState>,
    panel_wake: tokio::sync::Notify,
}

impl RelayState {
    fn new(cfg: RelayConfig) -> Arc<Self> {
        let fps = cfg.fps;
        let kbps = cfg.bitrate_kbps;
        Arc::new(Self {
            cfg,
            connected: AtomicBool::new(false),
            ready: AtomicBool::new(false),
            width: AtomicU32::new(0),
            height: AtomicU32::new(0),
            frame_seq: AtomicU64::new(0),
            latest_frame: RwLock::new(None),
            snap_cache: Mutex::new(None),
            panel_tx: Mutex::new(None),
            viewers: RwLock::new(HashMap::new()),
            next_viewer_id: AtomicU64::new(1),
            encoder: Mutex::new(EncoderState::new(fps, kbps)),
            panel_wake: tokio::sync::Notify::new(),
        })
    }

    async fn send_panel_raw(&self, data: Bytes) {
        if let Some(tx) = self.panel_tx.lock().await.as_ref() {
            let _ = tx.try_send(data);
        }
    }

    async fn send_touch(&self, phase: u32, x: f32, y: f32, finger: u32) {
        let mut buf = BytesMut::with_capacity(20);
        buf.put_u32_le(TOUCH_MAGIC);
        buf.put_u32_le(finger);
        buf.put_u32_le(phase);
        buf.put_f32_le(x.clamp(0.0, 1.0));
        buf.put_f32_le(y.clamp(0.0, 1.0));
        self.send_panel_raw(buf.freeze()).await;
    }

    async fn send_key(self: &Arc<Self>, name: &str) {
        let pair = match name {
            "power" => (0x0Cu32, 0x30u32),
            "volup" => (0x0C, 0xE9),
            "voldown" => (0x0C, 0xEA),
            "home" => (0x0C, 0x40),
            _ => return,
        };
        let mut down = BytesMut::with_capacity(20);
        down.put_u32_le(KEY_MAGIC);
        down.put_u32_le(pair.0);
        down.put_u32_le(pair.1);
        down.put_u32_le(1);
        down.put_u32_le(0);
        self.send_panel_raw(down.freeze()).await;

        let me = Arc::clone(self);
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(60)).await;
            let mut up = BytesMut::with_capacity(20);
            up.put_u32_le(KEY_MAGIC);
            up.put_u32_le(pair.0);
            up.put_u32_le(pair.1);
            up.put_u32_le(0);
            up.put_u32_le(0);
            me.send_panel_raw(up.freeze()).await;
        });
    }

    async fn send_swipe(self: &Arc<Self>, x0: f32, y0: f32, x1: f32, y1: f32, dur_s: f32) {
        let dur = dur_s.clamp(0.02, 5.0);
        let steps = ((dur * 40.0).round() as u32).clamp(4, 20);
        let interval = Duration::from_millis(((dur * 1000.0) / steps as f32).max(8.0) as u64);
        let me = Arc::clone(self);
        tokio::spawn(async move {
            me.send_touch(0, x0, y0, 1).await;
            for step in 1..=steps {
                tokio::time::sleep(interval).await;
                let t = step as f32 / steps as f32;
                me.send_touch(1, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, 1).await;
            }
            me.send_touch(2, x1, y1, 1).await;
        });
    }

    async fn stop_encoder(&self) {
        let mut enc = self.encoder.lock().await;
        enc.stdin = None;
        if let Some(mut child) = enc.child.take() {
            let _ = child.kill().await;
        }
        enc.sps = None;
        enc.pps = None;
        enc.gop.clear();
        enc.gop_bytes = 0;
    }

    async fn ensure_encoder(self: &Arc<Self>) {
        let w = self.width.load(Ordering::Relaxed);
        let h = self.height.load(Ordering::Relaxed);
        if w < 2 || h < 2 {
            return;
        }
        let mut enc = self.encoder.lock().await;
        if enc.child.is_some() {
            return;
        }
        let (fps, kbps) = enc.profile.params(enc.fps, enc.bitrate_kbps);
        let out_w = (self.cfg.out_width.min(w)) & !1;
        let gop_size = (fps * 2).max(16).to_string();
        let bitrate = format!("{}k", kbps);
        let bufsize = format!("{}k", kbps);

        let mut cmd = Command::new("ffmpeg");
        let size_arg = format!("{}x{}", w, h);
        let fps_arg = fps.to_string();
        let mut ff_args: Vec<String> = vec![
            "-loglevel".into(), "error".into(),
            "-fflags".into(), "nobuffer".into(),
            "-flags".into(), "low_delay".into(),
        ];
        if self.cfg.encoder == HwEncoder::Vaapi {
            ff_args.extend(["-vaapi_device".into(), "/dev/dri/renderD128".into()]);
        }
        ff_args.extend([
            "-f".into(), "rawvideo".into(),
            "-pix_fmt".into(), "rgba".into(),
            "-s".into(), size_arg,
            "-r".into(), fps_arg,
            "-i".into(), "pipe:0".into(),
        ]);
        match self.cfg.encoder {
            HwEncoder::Rkmpp => {
                ff_args.extend([
                    "-vf".into(), format!("scale={}:-2,format=nv12", out_w),
                    "-c:v".into(), "h264_rkmpp".into(),
                    "-rc_mode".into(), "CBR".into(),
                    "-g".into(), gop_size,
                    "-b:v".into(), bitrate.clone(),
                    "-maxrate".into(), bitrate,
                    "-bufsize".into(), bufsize,
                ]);
            }
            HwEncoder::Vaapi => {
                ff_args.extend([
                    "-vf".into(), format!("scale={}:-2,format=nv12,hwupload", out_w),
                    "-c:v".into(), "h264_vaapi".into(),
                    "-g".into(), gop_size,
                    "-b:v".into(), bitrate.clone(),
                    "-maxrate".into(), bitrate,
                    "-bufsize".into(), bufsize,
                ]);
            }
            HwEncoder::Nvenc => {
                ff_args.extend([
                    "-vf".into(), format!("scale={}:-2", out_w),
                    "-c:v".into(), "h264_nvenc".into(),
                    "-preset".into(), "p1".into(),
                    "-tune".into(), "ull".into(),
                    "-pix_fmt".into(), "yuv420p".into(),
                    "-g".into(), gop_size,
                    "-b:v".into(), bitrate.clone(),
                    "-maxrate".into(), bitrate,
                    "-bufsize".into(), bufsize,
                ]);
            }
            HwEncoder::Libx264 => {
                ff_args.extend([
                    "-vf".into(), format!("scale={}:-2", out_w),
                    "-c:v".into(), "libx264".into(),
                    "-preset".into(), "ultrafast".into(),
                    "-tune".into(), "zerolatency".into(),
                    "-profile:v".into(), "baseline".into(),
                    "-pix_fmt".into(), "yuv420p".into(),
                    "-g".into(), gop_size,
                    "-b:v".into(), bitrate.clone(),
                    "-maxrate".into(), bitrate,
                    "-bufsize".into(), bufsize,
                    "-threads".into(), "1".into(),
                ]);
            }
        }
        ff_args.extend(["-f".into(), "h264".into(), "pipe:1".into()]);
        cmd.args(&ff_args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .kill_on_drop(true);

        match cmd.spawn() {
            Ok(mut child) => {
                let stdin = child.stdin.take();
                let stdout = child.stdout.take();
                enc.stdin = stdin;
                enc.child = Some(child);
                enc.gop.clear();
                enc.gop_bytes = 0;
                drop(enc);

                if let Some(out) = stdout {
                    let me = Arc::clone(self);
                    tokio::spawn(async move {
                        h264_reader_loop(me, out).await;
                    });
                }
            }
            Err(e) => {
                warn!("ffmpeg spawn failed: {}", e);
            }
        }
    }

    async fn fanout_nal(self: &Arc<Self>, is_key: bool, payload: Bytes) {
        let mut pkt = BytesMut::with_capacity(1 + payload.len());
        pkt.put_u8(if is_key { 1 } else { 0 });
        pkt.extend_from_slice(&payload);
        let packet = pkt.freeze();

        let mut dropped_any = false;
        {
            let mut enc = self.encoder.lock().await;
            if is_key {
                enc.gop.clear();
                enc.gop_bytes = 0;
            }
            if (is_key || !enc.gop.is_empty())
                && enc.gop.len() < 48
                && enc.gop_bytes + packet.len() <= 384 * 1024
            {
                enc.gop_bytes += packet.len();
                enc.gop.push(packet.clone());
            } else if !is_key {
                enc.gop.clear();
                enc.gop_bytes = 0;
            }
        }

        let viewers: Vec<Arc<ViewerHandle>> = self.viewers.read().await.values().cloned().collect();
        for v in viewers {
            if !is_key && v.needs_key.load(Ordering::Relaxed) {
                continue;
            }
            match v.tx.try_send(ViewerMsg::Video(packet.clone())) {
                Ok(()) => {
                    if is_key {
                        v.needs_key.store(false, Ordering::Relaxed);
                    }
                }
                Err(_) => {
                    // Weak-network backpressure: drop frame and wait for next IDR
                    v.needs_key.store(true, Ordering::Relaxed);
                    dropped_any = true;
                }
            }
        }

        // Weak-network adaptive bitrate/FPS controller
        if dropped_any {
            let mut should_restart = false;
            {
                let mut enc = self.encoder.lock().await;
                enc.drop_count += 1;
                enc.last_drop = Some(Instant::now());
                if enc.drop_count >= 4 {
                    let next = match enc.profile {
                        NetProfile::Normal => NetProfile::Weak,
                        NetProfile::Weak => NetProfile::UltraWeak,
                        NetProfile::UltraWeak => NetProfile::UltraWeak,
                    };
                    if next != enc.profile {
                        enc.profile = next;
                        enc.drop_count = 0;
                        should_restart = true;
                        info!(id = %self.cfg.instance_id, ?next, "Weak-network downgrade triggered");
                    }
                }
            }
            if should_restart {
                let me = Arc::clone(self);
                tokio::spawn(async move {
                    me.stop_encoder().await;
                });
            }
        } else {
            let mut should_upgrade = false;
            {
                let mut enc = self.encoder.lock().await;
                if enc.profile != NetProfile::Normal {
                    if enc.last_drop.map(|t| t.elapsed() >= Duration::from_secs(15)).unwrap_or(true) {
                        enc.profile = match enc.profile {
                            NetProfile::UltraWeak => NetProfile::Weak,
                            NetProfile::Weak => NetProfile::Normal,
                            NetProfile::Normal => NetProfile::Normal,
                        };
                        enc.drop_count = 0;
                        enc.last_drop = Some(Instant::now());
                        should_upgrade = true;
                        info!(id = %self.cfg.instance_id, profile = ?enc.profile, "Network recovered, upgrading stream");
                    }
                }
            }
            if should_upgrade {
                let me = Arc::clone(self);
                tokio::spawn(async move {
                    me.stop_encoder().await;
                });
            }
        }
    }

    async fn render_snapshot(self: &Arc<Self>) -> Option<Bytes> {
        let cur_seq = self.frame_seq.load(Ordering::Relaxed);
        {
            let guard = self.snap_cache.lock().await;
            if let Some(c) = guard.as_ref() {
                if c.seq == cur_seq || c.at.elapsed() < Duration::from_millis(1200) {
                    return Some(c.jpeg.clone());
                }
            }
        }
        self.panel_wake.notify_one();
        let slot = {
            let g = self.latest_frame.read().await;
            g.as_ref().map(|s| (s.rgba.clone(), s.width, s.height, s.seq))
        };
        let (rgba, w, h, seq) = match slot {
            Some(v) => v,
            None => {
                tokio::time::sleep(Duration::from_millis(350)).await;
                let g = self.latest_frame.read().await;
                g.as_ref().map(|s| (s.rgba.clone(), s.width, s.height, s.seq))?
            }
        };
        let out_w = (270u32.min(w)) & !1;
        let mut child = Command::new("ffmpeg")
            .args([
                "-loglevel", "error", "-filter_threads", "1",
                "-f", "rawvideo", "-pix_fmt", "rgba", "-s", &format!("{}x{}", w, h), "-i", "pipe:0",
                "-vf", &format!("scale={}:-2", out_w),
                "-frames:v", "1", "-threads", "1", "-q:v", "6", "-f", "mjpeg", "pipe:1",
            ])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .ok()?;
        if let Some(mut stdin) = child.stdin.take() {
            let _ = stdin.write_all(&rgba).await;
            let _ = stdin.shutdown().await;
        }
        let out = tokio::time::timeout(Duration::from_secs(4), child.wait_with_output()).await.ok()?.ok()?;
        if !out.status.success() || out.stdout.is_empty() {
            return None;
        }
        let jpeg = Bytes::from(out.stdout);
        let mut guard = self.snap_cache.lock().await;
        *guard = Some(SnapCache { jpeg: jpeg.clone(), seq, at: Instant::now() });
        Some(jpeg)
    }
}

async fn h264_reader_loop(state: Arc<RelayState>, mut stdout: tokio::process::ChildStdout) {
    let mut buf = Vec::with_capacity(64 * 1024);
    let mut chunk = [0u8; 16384];
    loop {
        let n = match stdout.read(&mut chunk).await {
            Ok(0) | Err(_) => break,
            Ok(n) => n,
        };
        buf.extend_from_slice(&chunk[..n]);
        while let Some((start, next)) = find_nal_span(&buf) {
            let nal = Bytes::copy_from_slice(&buf[start..next]);
            buf.drain(..next);
            let sc_len = if nal.len() >= 4 && nal[0] == 0 && nal[1] == 0 && nal[2] == 0 && nal[3] == 1 { 4 } else { 3 };
            if nal.len() <= sc_len {
                continue;
            }
            let ntype = nal[sc_len] & 0x1f;
            if ntype == 7 {
                state.encoder.lock().await.sps = Some(nal);
            } else if ntype == 8 {
                state.encoder.lock().await.pps = Some(nal);
            } else if ntype == 5 {
                let (sps, pps) = {
                    let e = state.encoder.lock().await;
                    (e.sps.clone(), e.pps.clone())
                };
                let mut combined = BytesMut::with_capacity(
                    sps.as_ref().map(|b| b.len()).unwrap_or(0)
                        + pps.as_ref().map(|b| b.len()).unwrap_or(0)
                        + nal.len(),
                );
                if let Some(s) = sps { combined.extend_from_slice(&s); }
                if let Some(p) = pps { combined.extend_from_slice(&p); }
                combined.extend_from_slice(&nal);
                state.fanout_nal(true, combined.freeze()).await;
            } else if ntype == 1 {
                state.fanout_nal(false, nal).await;
            }
        }
    }
}

fn find_nal_span(buf: &[u8]) -> Option<(usize, usize)> {
    let first = find_start_code(buf, 0)?;
    let second = find_start_code(buf, first + 3)?;
    Some((first, second))
}

fn find_start_code(buf: &[u8], from: usize) -> Option<usize> {
    if buf.len() < from + 4 {
        return None;
    }
    for i in from..=(buf.len() - 4) {
        if buf[i] == 0 && buf[i + 1] == 0 && (buf[i + 2] == 1 || (buf[i + 2] == 0 && buf[i + 3] == 1)) {
            return Some(i);
        }
    }
    None
}

async fn panel_loop(state: Arc<RelayState>) {
    loop {
        let addr = format!("{}:{}", state.cfg.panel_host, state.cfg.panel_port);
        match TcpStream::connect(&addr).await {
            Ok(sock) => {
                let _ = sock.set_nodelay(true);
                state.connected.store(true, Ordering::Relaxed);
                let (mut rd, mut wr) = sock.into_split();
                let (tx, mut rx) = mpsc::channel::<Bytes>(64);
                *state.panel_tx.lock().await = Some(tx);

                let writer = tokio::spawn(async move {
                    while let Some(msg) = rx.recv().await {
                        if wr.write_all(&msg).await.is_err() {
                            break;
                        }
                    }
                });

                let mut hdr = [0u8; 16];
                loop {
                    if rd.read_exact(&mut hdr).await.is_err() {
                        break;
                    }
                    let magic = u32::from_le_bytes(hdr[0..4].try_into().unwrap());
                    if magic != FRAME_MAGIC {
                        continue;
                    }
                    let w = u32::from_le_bytes(hdr[4..8].try_into().unwrap());
                    let h = u32::from_le_bytes(hdr[8..12].try_into().unwrap());
                    let bytes = (w as usize).saturating_mul(h as usize).saturating_mul(4);
                    if w < 2 || h < 2 || w > 8192 || h > 8192 || bytes > MAX_FRAME_BYTES {
                        break;
                    }
                    let mut frame = vec![0u8; bytes];
                    if rd.read_exact(&mut frame).await.is_err() {
                        break;
                    }
                    let rgba = Bytes::from(frame);
                    let prev_w = state.width.swap(w, Ordering::Relaxed);
                    let prev_h = state.height.swap(h, Ordering::Relaxed);
                    state.ready.store(true, Ordering::Relaxed);
                    let seq = state.frame_seq.fetch_add(1, Ordering::Relaxed) + 1;
                    *state.latest_frame.write().await = Some(FrameSlot { rgba: rgba.clone(), width: w, height: h, seq });

                    if prev_w != w || prev_h != h {
                        let meta = serde_json::json!({ "type": "meta", "width": w, "height": h }).to_string();
                        for v in state.viewers.read().await.values() {
                            let _ = v.tx.try_send(ViewerMsg::Meta(meta.clone()));
                        }
                    }

                    let viewer_count = state.viewers.read().await.len();
                    if viewer_count == 0 {
                        // On-demand standby: release panel TCP socket when idle
                        state.stop_encoder().await;
                        break;
                    }
                    state.ensure_encoder().await;
                    let write_failed = {
                        let mut enc = state.encoder.lock().await;
                        if let Some(stdin) = enc.stdin.as_mut() {
                            stdin.write_all(&rgba).await.is_err()
                        } else {
                            false
                        }
                    };
                    if write_failed {
                        warn!(id = %state.cfg.instance_id, "ffmpeg stdin broken, restarting encoder");
                        state.stop_encoder().await;
                    }
                }

                writer.abort();
                *state.panel_tx.lock().await = None;
                state.connected.store(false, Ordering::Relaxed);
            }
            Err(_) => {
                state.connected.store(false, Ordering::Relaxed);
            }
        }

        // Wait until a viewer/snapshot wakes us or probe interval elapses
        let idle_wait = if state.ready.load(Ordering::Relaxed) {
            Duration::from_secs(20)
        } else {
            Duration::from_millis(1500)
        };
        tokio::select! {
            _ = state.panel_wake.notified() => {},
            _ = tokio::time::sleep(idle_wait) => {},
        }
    }
}

#[derive(Deserialize)]
struct IdQuery {
    id: Option<String>,
}

async fn status_or_ws(
    ws: Option<WebSocketUpgrade>,
    Query(q): Query<IdQuery>,
    State(state): State<Arc<RelayState>>,
) -> Response {
    if let Some(req_id) = q.id.as_deref() {
        if !state.cfg.instance_id.is_empty() && req_id != state.cfg.instance_id {
            return StatusCode::CONFLICT.into_response();
        }
    }
    if let Some(ws) = ws {
        return ws.on_upgrade(move |socket| handle_ws(socket, state));
    }
    let enc = state.encoder.lock().await;
    let viewers = state.viewers.read().await.len();
    Json(serde_json::json!({
        "id": state.cfg.instance_id,
        "instance_id": state.cfg.instance_id,
        "ready": state.ready.load(Ordering::Relaxed),
        "connected": state.connected.load(Ordering::Relaxed),
        "width": state.width.load(Ordering::Relaxed),
        "height": state.height.load(Ordering::Relaxed),
        "viewers": viewers,
        "encoding": enc.child.is_some(),
        "fps": enc.fps,
        "bitrate": format!("{}k", enc.bitrate_kbps),
        "profile": enc.profile,
        "encoder": state.cfg.encoder.as_str(),
        "engine": "rust"
    }))
    .into_response()
}

async fn snapshot_handler(
    Query(q): Query<IdQuery>,
    State(state): State<Arc<RelayState>>,
) -> Response {
    if let Some(req_id) = q.id.as_deref() {
        if !state.cfg.instance_id.is_empty() && req_id != state.cfg.instance_id {
            return StatusCode::CONFLICT.into_response();
        }
    }
    match state.render_snapshot().await {
        Some(jpg) => (
            StatusCode::OK,
            [
                (header::CONTENT_TYPE, "image/jpeg"),
                (header::CACHE_CONTROL, "no-store"),
            ],
            jpg,
        )
            .into_response(),
        None => (StatusCode::SERVICE_UNAVAILABLE, "No iOS frame yet").into_response(),
    }
}

#[derive(Deserialize)]
struct ControlMsg {
    t: String,
    p: Option<u32>,
    x: Option<f32>,
    y: Option<f32>,
    f: Option<u32>,
    name: Option<String>,
    x0: Option<f32>,
    y0: Option<f32>,
    x1: Option<f32>,
    y1: Option<f32>,
    d: Option<f32>,
    fps: Option<u32>,
    bitrate: Option<u32>,
}

async fn handle_ws(socket: WebSocket, state: Arc<RelayState>) {
    let (mut ws_tx, mut ws_rx) = socket.split();
    let (tx, mut rx) = mpsc::channel::<ViewerMsg>(VIEWER_QUEUE_CAP);
    let vid = state.next_viewer_id.fetch_add(1, Ordering::Relaxed);
    let handle = Arc::new(ViewerHandle {
        tx: tx.clone(),
        needs_key: AtomicBool::new(true),
    });

    let w = state.width.load(Ordering::Relaxed);
    let h = state.height.load(Ordering::Relaxed);
    if w > 0 && h > 0 {
        let meta = serde_json::json!({ "type": "meta", "width": w, "height": h }).to_string();
        let _ = tx.try_send(ViewerMsg::Meta(meta));
    }
    {
        let enc = state.encoder.lock().await;
        if !enc.gop.is_empty() {
            for pkt in &enc.gop {
                let _ = tx.try_send(ViewerMsg::Video(pkt.clone()));
            }
            handle.needs_key.store(false, Ordering::Relaxed);
        }
    }

    state.viewers.write().await.insert(vid, handle);
    state.panel_wake.notify_one();

    let writer = tokio::spawn(async move {
        while let Some(msg) = rx.recv().await {
            let res = match msg {
                ViewerMsg::Video(b) => ws_tx.send(Message::Binary(b.to_vec())).await,
                ViewerMsg::Meta(s) => ws_tx.send(Message::Text(s)).await,
            };
            if res.is_err() {
                break;
            }
        }
    });

    while let Some(Ok(msg)) = ws_rx.next().await {
        if let Message::Text(txt) = msg {
            if let Ok(ctrl) = serde_json::from_str::<ControlMsg>(&txt) {
                match ctrl.t.as_str() {
                    "touch" => {
                        state
                            .send_touch(
                                ctrl.p.unwrap_or(0),
                                ctrl.x.unwrap_or(0.5),
                                ctrl.y.unwrap_or(0.5),
                                ctrl.f.unwrap_or(1),
                            )
                            .await;
                    }
                    "key" => {
                        if let Some(name) = ctrl.name.as_deref() {
                            state.send_key(name).await;
                        }
                    }
                    "swipe" => {
                        state
                            .send_swipe(
                                ctrl.x0.unwrap_or(0.5),
                                ctrl.y0.unwrap_or(0.75),
                                ctrl.x1.unwrap_or(0.5),
                                ctrl.y1.unwrap_or(0.25),
                                ctrl.d.unwrap_or(0.25),
                            )
                            .await;
                    }
                    "quality" => {
                        let mut restart = false;
                        {
                            let mut enc = state.encoder.lock().await;
                            if let Some(fps) = ctrl.fps {
                                let clamped = fps.clamp(5, 60);
                                if clamped != enc.fps {
                                    enc.fps = clamped;
                                    restart = true;
                                }
                            }
                            if let Some(bps) = ctrl.bitrate {
                                let kbps = (bps / 1000).clamp(200, 8000);
                                if kbps != enc.bitrate_kbps {
                                    enc.bitrate_kbps = kbps;
                                    restart = true;
                                }
                            }
                        }
                        if restart {
                            state.stop_encoder().await;
                            state.ensure_encoder().await;
                        }
                    }
                    _ => {}
                }
            }
        }
    }

    writer.abort();
    state.viewers.write().await.remove(&vid);
    if state.viewers.read().await.is_empty() {
        state.stop_encoder().await;
    }
}

async fn serve_instance(cfg: RelayConfig) {
    let bind_addr: SocketAddr = format!("{}:{}", cfg.ws_host, cfg.ws_port)
        .parse()
        .expect("invalid bind addr");
    let state = RelayState::new(cfg.clone());
    tokio::spawn(panel_loop(Arc::clone(&state)));

    let app = Router::new()
        .route("/", get(status_or_ws))
        .route("/snapshot.jpg", get(snapshot_handler))
        .with_state(state);

    let listener = TcpListener::bind(bind_addr).await.expect("bind ws_port");
    info!(
        "[kiloray-relay-rs] ws://{} -> {}:{} ({})",
        bind_addr, cfg.panel_host, cfg.panel_port, cfg.instance_id
    );
    let _ = axum::serve(listener, app).await;
}

fn parse_cli() -> RelayConfig {
    let mut encoder_pref = std::env::var("KILORAY_ENCODER").unwrap_or_else(|_| "auto".into());
    let mut cfg = RelayConfig {
        instance_id: String::new(),
        panel_host: "127.0.0.1".into(),
        panel_port: 27042,
        ws_host: "127.0.0.1".into(),
        ws_port: 19400,
        out_width: 480,
        fps: 24,
        bitrate_kbps: 1000,
        encoder: HwEncoder::Libx264,
    };
    let args: Vec<String> = std::env::args().collect();
    let mut i = 1;
    while i + 1 < args.len() {
        match args[i].as_str() {
            "--instance-id" => cfg.instance_id = args[i + 1].clone(),
            "--panel-host" => cfg.panel_host = args[i + 1].clone(),
            "--panel-port" => cfg.panel_port = args[i + 1].parse().unwrap_or(cfg.panel_port),
            "--ws-host" => cfg.ws_host = args[i + 1].clone(),
            "--ws-port" => cfg.ws_port = args[i + 1].parse().unwrap_or(cfg.ws_port),
            "--width" => cfg.out_width = args[i + 1].parse().unwrap_or(cfg.out_width),
            "--fps" => cfg.fps = args[i + 1].parse().unwrap_or(cfg.fps),
            "--encoder" => encoder_pref = args[i + 1].clone(),
            "--bitrate" => {
                let s = args[i + 1].trim_end_matches('k').trim_end_matches('K');
                if let Ok(v) = s.parse::<u32>() {
                    cfg.bitrate_kbps = v;
                }
            }
            _ => {}
        }
        i += 2;
    }
    cfg.encoder = detect_encoder(&encoder_pref);
    cfg
}

#[tokio::main(flavor = "multi_thread", worker_threads = 2)]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()))
        .init();
    let cfg = parse_cli();
    serve_instance(cfg).await;
}
