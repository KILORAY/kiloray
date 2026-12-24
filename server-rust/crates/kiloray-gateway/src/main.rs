use base64::Engine;
use bytes::Bytes;
use hmac::{Hmac, Mac};
use http::{header, Method, Request, Response, StatusCode};
use http_body_util::{combinators::BoxBody, BodyExt, Full};
use hyper::{
    body::Incoming,
    client::conn::http1 as client_http1,
    server::conn::http1 as server_http1,
    service::service_fn,
};
use hyper_util::rt::TokioIo;
use rustls::pki_types::CertificateDer;
use serde::Deserialize;
use sha1::Sha1;
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    net::{Ipv4Addr, SocketAddr},
    sync::Arc,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use subtle::ConstantTimeEq;
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream, UdpSocket},
    sync::Mutex,
};
use tokio_rustls::TlsAcceptor;
use tracing::{error, info, warn};

type HmacSha256 = Hmac<Sha256>;
type RespBody = BoxBody<Bytes, hyper::Error>;

#[derive(Deserialize, Clone)]
struct PublicConfig {
    port: u16,
    token: String,
    cert: String,
    key: String,
    host: Option<String>,
    lan_network: Option<String>,
    #[serde(default)]
    relay_only: bool,
}

struct GatewayState {
    token: String,
    expected_auth: Vec<u8>,
    upstream_port: u16,
}

fn full_body(b: Bytes) -> RespBody {
    Full::new(b).map_err(|never| match never {}).boxed()
}

fn json_error(status: StatusCode) -> Response<RespBody> {
    let reason = status.canonical_reason().unwrap_or("Error");
    let body = serde_json::json!({
        "code": status.as_u16(),
        "msg": reason,
        "data": {}
    })
    .to_string();
    Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "application/json")
        .header(header::CACHE_CONTROL, "no-store")
        .header(header::CONNECTION, "close")
        .body(full_body(Bytes::from(body)))
        .unwrap()
}

fn is_valid_token(t: &str) -> bool {
    t.len() == 43
        && t.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

fn allowed_path(url: &str) -> bool {
    if url.bytes().any(|b| b == b'\\' || b == b'#' || b.is_ascii_whitespace()) {
        return false;
    }
    if url.contains("/../") || url.contains("/./") || url.ends_with("/..") || url.ends_with("/.") {
        return false;
    }
    const EXACT: &[&str] = &[
        "/api/images/capabilities",
        "/api/images/template/prewarm",
        "/api/images/template/status",
        "/api/images/template/delete",
    ];
    if EXACT.contains(&url) {
        return true;
    }
    const PREFIXES: &[&str] = &[
        "/v1/",
        "/android_api/",
        "/container_api/",
        "/ios_api/",
        "/backup/",
        "/certificate_manage/",
        "/interface_logs/",
        "/tunnel/",
        "/replica/",
    ];
    PREFIXES.iter().any(|p| url.starts_with(p))
}

fn is_authenticated(req: &Request<Incoming>, expected: &[u8]) -> bool {
    let actual = req
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .as_bytes();
    actual.len() == expected.len() && bool::from(actual.ct_eq(expected))
}

fn sign_relay_proof(token: &str, url: &str) -> String {
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let mut mac = HmacSha256::new_from_slice(token.as_bytes()).expect("hmac key");
    mac.update(format!("{}:{}", stamp, url).as_bytes());
    let hex: String = mac
        .finalize()
        .into_bytes()
        .iter()
        .map(|b| format!("{:02x}", b))
        .collect();
    format!("{}.{}", stamp, hex)
}

#[derive(Debug)]
struct ParsedWsPath {
    port: u16,
    preview: bool,
    ios_id: Option<String>,
    max_size: Option<u32>,
}

fn parse_stream_path(url: &str) -> Option<ParsedWsPath> {
    let rest = url.strip_prefix("/_kiloray/ws/")?;
    let (port_str, tail) = match rest.find(|c| c == '/' || c == '?') {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, ""),
    };
    if port_str.len() < 4 || port_str.len() > 5 || !port_str.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let port: u16 = port_str.parse().ok()?;
    if tail.is_empty() {
        return Some(ParsedWsPath {
            port,
            preview: false,
            ios_id: None,
            max_size: None,
        });
    }
    if tail == "/preview" {
        return Some(ParsedWsPath {
            port,
            preview: true,
            ios_id: None,
            max_size: None,
        });
    }
    if let Some(id) = tail.strip_prefix("?id=") {
        if id.len() == 23
            && id.starts_with("IOS")
            && id[3..]
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'A'..=b'F').contains(&b))
        {
            return Some(ParsedWsPath {
                port,
                preview: false,
                ios_id: Some(id.to_string()),
                max_size: None,
            });
        }
        return None;
    }
    if let Some(sz) = tail.strip_prefix("?max_size=") {
        if !sz.bytes().all(|b| b.is_ascii_digit()) || sz.starts_with('0') {
            return None;
        }
        let v: u32 = sz.parse().ok()?;
        if (128..=4096).contains(&v) {
            return Some(ParsedWsPath {
                port,
                preview: false,
                ios_id: None,
                max_size: Some(v),
            });
        }
    }
    None
}

async fn http_json_query(port: u16, method: &str, path: &str, body: &str) -> Option<serde_json::Value> {
    let mut stream = tokio::time::timeout(
        Duration::from_secs(4),
        TcpStream::connect(("127.0.0.1", port)),
    )
    .await
    .ok()?
    .ok()?;
    let req = if body.is_empty() {
        format!(
            "{} {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n",
            method, path, port
        )
    } else {
        format!(
            "{} {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
            method, path, port, body.len(), body
        )
    };
    stream.write_all(req.as_bytes()).await.ok()?;
    let mut raw = Vec::with_capacity(8192);
    let _ = tokio::time::timeout(Duration::from_secs(5), stream.read_to_end(&mut raw)).await.ok()?;
    let idx = raw.windows(4).position(|w| w == b"\r\n\r\n")?;
    serde_json::from_slice(&raw[idx + 4..]).ok()
}

async fn fetch_live_ports(upstream_port: u16) -> Result<HashMap<u16, String>, ()> {
    let mut map = HashMap::new();
    let android = http_json_query(upstream_port, "POST", "/container_api/v1/get_db", "{}")
        .await
        .ok_or(())?;
    if android.get("code").and_then(|v| v.as_i64()) != Some(200) {
        return Err(());
    }
    let list = android
        .get("data")
        .and_then(|d| d.get("list"))
        .and_then(|l| l.as_array())
        .ok_or(())?;
    for row in list {
        let running = row.get("state").and_then(|v| v.as_str()) == Some("running");
        let ready = row.get("stream_ready").and_then(|v| v.as_bool()) == Some(true)
            || row.get("relay_ready").and_then(|v| v.as_bool()) == Some(true);
        if !running || !ready {
            continue;
        }
        let port = row.get("tcp_port").and_then(|v| v.as_u64()).unwrap_or(0) as u16;
        let audio = row.get("tcp_audio_port").and_then(|v| v.as_u64()).unwrap_or(0) as u16;
        let ctrl = row.get("tcp_control_port").and_then(|v| v.as_u64()).unwrap_or(0) as u16;
        if port >= 18200 && port <= 49997 && audio == port + 1 && ctrl == port + 2 {
            map.insert(port, "video".into());
            map.insert(port + 1, "audio".into());
            map.insert(port + 2, "control".into());
        }
    }
    if let Some(ios) = http_json_query(upstream_port, "GET", "/ios_api/v1/list?probe=0", "").await {
        if ios.get("code").and_then(|v| v.as_i64()) == Some(200) {
            if let Some(vms) = ios.get("data").and_then(|d| d.get("list")).and_then(|l| l.as_array()) {
                for vm in vms {
                    if vm.get("state").and_then(|v| v.as_str()) != Some("running") {
                        continue;
                    }
                    let id = vm.get("id").and_then(|v| v.as_str()).unwrap_or("");
                    let ws_port = vm
                        .get("ws_port")
                        .and_then(|v| v.as_u64())
                        .or_else(|| vm.get("web_port").and_then(|v| v.as_u64()).map(|p| p + 1000))
                        .unwrap_or(0) as u16;
                    if id.len() == 23
                        && id.starts_with("IOS")
                        && (19400..=19999).contains(&ws_port)
                        && !map.contains_key(&ws_port)
                    {
                        map.insert(ws_port, id.to_string());
                    }
                }
            }
        }
    }
    Ok(map)
}

async fn handle_request(
    mut req: Request<Incoming>,
    state: Arc<GatewayState>,
) -> Result<Response<RespBody>, hyper::Error> {
    if !is_authenticated(&req, &state.expected_auth) {
        return Ok(json_error(StatusCode::UNAUTHORIZED));
    }

    // Check WebSocket upgrade
    let is_upgrade = req
        .headers()
        .get(header::UPGRADE)
        .and_then(|v| v.to_str().ok())
        .map(|s| s.eq_ignore_ascii_case("websocket"))
        .unwrap_or(false);

    if is_upgrade {
        if req.method() != Method::GET {
            return Ok(json_error(StatusCode::BAD_REQUEST));
        }
        let path_str = req.uri().path_and_query().map(|pq| pq.as_str()).unwrap_or("/");
        let parsed = match parse_stream_path(path_str) {
            Some(p) => p,
            None => return Ok(json_error(StatusCode::NOT_FOUND)),
        };
        let ws_key = match req.headers().get("sec-websocket-key").and_then(|v| v.to_str().ok()) {
            Some(k) if k.len() == 24 && k.ends_with("==") => k.to_string(),
            _ => return Ok(json_error(StatusCode::BAD_REQUEST)),
        };
        let ports = match fetch_live_ports(state.upstream_port).await {
            Ok(m) => m,
            Err(()) => return Ok(json_error(StatusCode::SERVICE_UNAVAILABLE)),
        };
        let role = match ports.get(&parsed.port) {
            Some(r) => r.clone(),
            None => return Ok(json_error(StatusCode::FORBIDDEN)),
        };
        if (parsed.preview || parsed.max_size.is_some()) && role != "video" {
            return Ok(json_error(StatusCode::FORBIDDEN));
        }
        if role.starts_with("IOS") {
            if parsed.ios_id.as_deref() != Some(role.as_str()) {
                return Ok(json_error(StatusCode::FORBIDDEN));
            }
        } else if parsed.ios_id.is_some() {
            return Ok(json_error(StatusCode::FORBIDDEN));
        }
        let upstream_path = if role.starts_with("IOS") {
            format!("/?id={}", role)
        } else if let Some(sz) = parsed.max_size {
            format!("/?max_size={}", sz)
        } else if parsed.preview {
            "/preview".into()
        } else {
            "/".into()
        };

        // Connect upstream and perform WebSocket handshake before returning 101
        let mut peer = match tokio::time::timeout(
            Duration::from_secs(10),
            TcpStream::connect(("127.0.0.1", parsed.port)),
        )
        .await
        {
            Ok(Ok(s)) => s,
            _ => return Ok(json_error(StatusCode::BAD_GATEWAY)),
        };
        let _ = peer.set_nodelay(true);
        let handshake = format!(
            "GET {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Key: {}\r\nSec-WebSocket-Version: 13\r\n\r\n",
            upstream_path, parsed.port, ws_key
        );
        if peer.write_all(handshake.as_bytes()).await.is_err() {
            return Ok(json_error(StatusCode::BAD_GATEWAY));
        }
        let mut resp_buf = vec![0u8; 4096];
        let mut filled = 0;
        let header_end = loop {
            match tokio::time::timeout(Duration::from_secs(10), peer.read(&mut resp_buf[filled..])).await {
                Ok(Ok(0)) | Ok(Err(_)) | Err(_) => return Ok(json_error(StatusCode::BAD_GATEWAY)),
                Ok(Ok(n)) => {
                    filled += n;
                    if let Some(pos) = resp_buf[..filled].windows(4).position(|w| w == b"\r\n\r\n") {
                        break pos + 4;
                    }
                    if filled >= resp_buf.len() {
                        return Ok(json_error(StatusCode::BAD_GATEWAY));
                    }
                }
            }
        };
        let head_str = String::from_utf8_lossy(&resp_buf[..header_end]);
        if !head_str.starts_with("HTTP/1.1 101") {
            return Ok(json_error(StatusCode::BAD_GATEWAY));
        }
        let mut hasher = Sha1::new();
        hasher.update(format!("{}258EAFA5-E914-47DA-95CA-C5AB0DC85B11", ws_key).as_bytes());
        let expected_accept = base64::engine::general_purpose::STANDARD.encode(hasher.finalize());
        let pending = resp_buf[header_end..filled].to_vec();

        tokio::spawn(async move {
            if let Ok(upgraded) = hyper::upgrade::on(&mut req).await {
                let mut client = TokioIo::new(upgraded);
                if !pending.is_empty() {
                    let _ = client.write_all(&pending).await;
                }
                let _ = tokio::io::copy_bidirectional(&mut client, &mut peer).await;
            }
        });

        return Ok(Response::builder()
            .status(StatusCode::SWITCHING_PROTOCOLS)
            .header(header::CONNECTION, "Upgrade")
            .header(header::UPGRADE, "websocket")
            .header("sec-websocket-accept", expected_accept)
            .body(full_body(Bytes::new()))
            .unwrap());
    }

    // Standard HTTP forward
    let method = req.method().clone();
    let path_str = req.uri().path_and_query().map(|pq| pq.as_str()).unwrap_or("/").to_string();
    if !allowed_path(&path_str) || (method != Method::GET && method != Method::POST) {
        return Ok(json_error(StatusCode::NOT_FOUND));
    }
    if req.headers().contains_key(header::TRANSFER_ENCODING) {
        return Ok(json_error(StatusCode::BAD_REQUEST));
    }

    let stream = match TcpStream::connect(("127.0.0.1", state.upstream_port)).await {
        Ok(s) => s,
        Err(_) => return Ok(json_error(StatusCode::BAD_GATEWAY)),
    };
    let _ = stream.set_nodelay(true);
    let io = TokioIo::new(stream);
    let (mut sender, conn) = match client_http1::handshake(io).await {
        Ok(v) => v,
        Err(_) => return Ok(json_error(StatusCode::BAD_GATEWAY)),
    };
    tokio::spawn(async move {
        let _ = conn.await;
    });

    let mut out_builder = Request::builder()
        .method(method.clone())
        .uri(&path_str)
        .header(header::HOST, format!("127.0.0.1:{}", state.upstream_port));

    for name in [
        "content-type",
        "content-length",
        "idempotency-key",
        "x-idempotency-key",
        "x-kiloray-build",
    ] {
        if let Some(val) = req.headers().get(name) {
            out_builder = out_builder.header(name, val);
        }
    }
    if method == Method::POST
        && matches!(
            path_str.as_str(),
            "/tunnel/enable" | "/tunnel/disable" | "/v1/automation"
        )
    {
        out_builder = out_builder.header("x-kiloray-relay", sign_relay_proof(&state.token, &path_str));
    }

    let out_req = out_builder.body(req.into_body()).unwrap();
    let upstream_res = match sender.send_request(out_req).await {
        Ok(r) => r,
        Err(_) => return Ok(json_error(StatusCode::BAD_GATEWAY)),
    };

    let mut res_builder = Response::builder()
        .status(upstream_res.status())
        .header(header::CACHE_CONTROL, "no-store")
        .header("x-content-type-options", "nosniff");
    for name in ["content-type", "content-disposition", "content-length"] {
        if let Some(val) = upstream_res.headers().get(name) {
            res_builder = res_builder.header(name, val);
        }
    }
    Ok(res_builder.body(upstream_res.into_body().boxed()).unwrap())
}

fn parse_cidr(cidr: &str) -> Option<(u32, u32)> {
    let (ip_s, p_s) = cidr.split_once('/')?;
    let ip: Ipv4Addr = ip_s.parse().ok()?;
    let prefix: u32 = p_s.parse().ok()?;
    if prefix > 32 {
        return None;
    }
    let mask = if prefix == 0 { 0 } else { !0u32 << (32 - prefix) };
    Some((u32::from(ip) & mask, mask))
}

async fn run_discovery(cfg: PublicConfig, cert_der: Vec<u8>) {
    if cfg.relay_only {
        return;
    }
    let Some(network) = cfg.lan_network.as_deref() else { return };
    let Some((net_ip, mask)) = parse_cidr(network) else { return };
    let Some(host_ip) = cfg.host.as_deref().and_then(|s| s.parse::<Ipv4Addr>().ok()) else { return };
    if (u32::from(host_ip) & mask) != net_ip {
        return;
    }
    let digest: String = Sha256::digest(&cert_der)
        .iter()
        .map(|b| format!("{:02x}", b))
        .collect();
    let sock = match UdpSocket::bind("0.0.0.0:7678").await {
        Ok(s) => s,
        Err(e) => {
            warn!("LAN discovery unavailable: {}", e);
            return;
        }
    };
    info!("KILORAY LAN discovery listening on UDP 7678");
    let recent: Mutex<HashMap<Ipv4Addr, Instant>> = Mutex::new(HashMap::new());
    let mut buf = [0u8; 128];
    loop {
        let Ok((n, peer)) = sock.recv_from(&mut buf).await else { continue };
        let SocketAddr::V4(v4) = peer else { continue };
        if n != 43 || v4.port() < 1024 || (u32::from(*v4.ip()) & mask) != net_ip {
            continue;
        }
        let Ok(msg) = std::str::from_utf8(&buf[..n]) else { continue };
        let Some(nonce) = msg.strip_prefix("KILORAY/1? ") else { continue };
        if nonce.len() != 32 || !nonce.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
            continue;
        }
        let mut r = recent.lock().await;
        let now = Instant::now();
        r.retain(|_, t| now.duration_since(*t) < Duration::from_millis(200));
        if r.len() >= 32 || r.contains_key(v4.ip()) {
            continue;
        }
        r.insert(*v4.ip(), now);
        drop(r);
        let reply = format!("KILORAY/1! {} {} {}", nonce, cfg.port, digest);
        let _ = sock.send_to(reply.as_bytes(), peer).await;
    }
}

#[tokio::main(flavor = "multi_thread", worker_threads = 2)]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()))
        .init();

    let cred_dir = std::env::var("CREDENTIALS_DIRECTORY").unwrap_or_else(|_| "/etc/kiloray".into());
    let cfg_path = std::path::Path::new(&cred_dir).join("public.json");
    let raw = std::fs::read_to_string(&cfg_path).expect("read public.json");
    let cfg: PublicConfig = serde_json::from_str(&raw).expect("parse public.json");
    assert!(is_valid_token(&cfg.token), "Invalid controller credential");
    assert!(cfg.port >= 1024, "Invalid HTTPS port");

    let mut cert_reader = std::io::Cursor::new(cfg.cert.as_bytes());
    let certs: Vec<CertificateDer<'static>> = rustls_pemfile::certs(&mut cert_reader)
        .collect::<Result<Vec<_>, _>>()
        .expect("parse cert pem");
    let first_cert_der = certs.first().expect("missing cert").as_ref().to_vec();

    let mut key_reader = std::io::Cursor::new(cfg.key.as_bytes());
    let key = rustls_pemfile::private_key(&mut key_reader)
        .expect("parse key pem")
        .expect("missing private key");

    let _ = rustls::crypto::ring::default_provider().install_default();
    let tls_cfg = rustls::ServerConfig::builder()
        .with_no_client_auth()
        .with_single_cert(certs, key)
        .expect("build tls config");
    let acceptor = TlsAcceptor::from(Arc::new(tls_cfg));

    let bind_host = if cfg.relay_only { "127.0.0.1" } else { "0.0.0.0" };
    let listener = TcpListener::bind((bind_host, cfg.port)).await.expect("bind https port");
    info!("[kiloray-gateway-rs] HTTPS listening on {}:{}", bind_host, cfg.port);

    tokio::spawn(run_discovery(cfg.clone(), first_cert_der));

    let state = Arc::new(GatewayState {
        expected_auth: format!("Bearer {}", cfg.token).into_bytes(),
        token: cfg.token,
        upstream_port: 18182,
    });

    loop {
        let Ok((stream, _)) = listener.accept().await else { continue };
        let _ = stream.set_nodelay(true);
        let acceptor = acceptor.clone();
        let state = Arc::clone(&state);
        tokio::spawn(async move {
            let Ok(tls_stream) = tokio::time::timeout(Duration::from_secs(10), acceptor.accept(stream)).await else { return };
            let Ok(tls_stream) = tls_stream else { return };
            let io = TokioIo::new(tls_stream);
            let svc = service_fn(move |req| handle_request(req, Arc::clone(&state)));
            if let Err(e) = server_http1::Builder::new()
                .keep_alive(true)
                .serve_connection(io, svc)
                .with_upgrades()
                .await
            {
                if !e.is_incomplete_message() {
                    error!("conn error: {}", e);
                }
            }
        });
    }
}
