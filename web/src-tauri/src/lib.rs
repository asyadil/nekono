use base64::{engine::general_purpose::STANDARD, Engine as _};
use serde::{Deserialize, Serialize};
use tauri::command;

const INNERTUBE_URL: &str = "https://www.youtube.com/youtubei/v1/player?prettyPrint=false";
const MAX_DURATION_S: u64 = 900;
const MAX_AUDIO_BYTES: usize = 25 * 1024 * 1024;
const PREFERRED_ITAGS: [i64; 4] = [140, 139, 251, 249];

#[derive(Serialize, Deserialize, Clone)]
#[serde(rename_all = "camelCase")]
pub struct YtAudioResult {
    pub video_id: String,
    pub title: String,
    pub author: String,
    pub mime: String,
    pub file_name: String,
    pub audio_base64: String,
}

#[derive(Deserialize, Clone)]
struct PlayerFormat {
    #[serde(default)]
    itag: i64,
    #[serde(rename = "mimeType")]
    mime_type: Option<String>,
    #[serde(rename = "bitrate")]
    bitrate: Option<i64>,
    #[serde(rename = "contentLength")]
    content_length: Option<String>,
    url: Option<String>,
}

#[derive(Deserialize, Clone, Default)]
struct PlayerDetails {
    title: Option<String>,
    author: Option<String>,
    #[serde(rename = "lengthSeconds")]
    length_seconds: Option<String>,
}

#[derive(Deserialize, Clone)]
struct PlayabilityStatus {
    status: Option<String>,
    reason: Option<String>,
}

#[derive(Deserialize, Clone)]
struct StreamingData {
    #[serde(rename = "adaptiveFormats")]
    adaptive_formats: Option<Vec<PlayerFormat>>,
}

#[derive(Deserialize, Clone)]
struct PlayerResponse {
    #[serde(rename = "playabilityStatus")]
    playability_status: Option<PlayabilityStatus>,
    #[serde(rename = "videoDetails")]
    video_details: Option<PlayerDetails>,
    #[serde(rename = "streamingData")]
    streaming_data: Option<StreamingData>,
}

fn parse_video_id(input: &str) -> Option<String> {
    let text = input.trim();
    if text.len() == 11 && text.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-') {
        return Some(text.to_string());
    }
    let parsed = if text.contains("://") {
        url::Url::parse(text).ok()?
    } else {
        url::Url::parse(&format!("https://{}", text)).ok()?
    };
    let host = parsed.host_str().unwrap_or("").to_lowercase();
    let host = host.trim_start_matches("www.").trim_start_matches("m.").trim_start_matches("music.");
    if host == "youtu.be" {
        let id = parsed.path().trim_start_matches('/').split('/').next().unwrap_or("");
        if id.len() == 11 {
            return Some(id.to_string());
        }
    }
    if host == "youtube.com" || host == "youtube-nocookie.com" {
        for (k, v) in parsed.query_pairs() {
            if k == "v" && v.len() == 11 {
                return Some(v.to_string());
            }
        }
        let segs: Vec<&str> = parsed.path().trim_start_matches('/').split('/').collect();
        if segs.len() >= 2
            && (segs[0] == "shorts"
                || segs[0] == "embed"
                || segs[0] == "live"
                || segs[0] == "v")
        {
            let id = segs[1];
            if id.len() == 11 {
                return Some(id.to_string());
            }
        }
    }
    None
}

fn safe_file_name(title: &str) -> String {
    let mut cleaned = String::new();
    for c in title.chars() {
        if "\\/:*?\"<>|".contains(c) {
            cleaned.push(' ');
        } else {
            cleaned.push(c);
        }
    }
    let cleaned: String = cleaned.split_whitespace().collect::<Vec<_>>().join(" ");
    let cleaned = if cleaned.is_empty() {
        "youtube".to_string()
    } else {
        cleaned
    };
    cleaned.chars().take(80).collect()
}

#[command]
async fn fetch_youtube_audio(url: String) -> Result<YtAudioResult, String> {
    let video_id = parse_video_id(&url).ok_or_else(|| "link YouTube tidak valid".to_string())?;

    let client = reqwest::Client::builder()
        .user_agent("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36")
        .build()
        .map_err(|e| e.to_string())?;

    let body = serde_json::json!({
        "context": { "client": { "clientName": "ANDROID_VR", "clientVersion": "1.62.27", "hl": "id", "gl": "ID" } },
        "videoId": video_id,
        "contentCheckOk": true,
        "racyCheckOk": true
    });

    let resp = client
        .post(INNERTUBE_URL)
        .json(&body)
        .send()
        .await
        .map_err(|e| format!("permintaan YouTube gagal: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("YouTube menolak permintaan (kode {})", resp.status()));
    }
    let text = resp.text().await.map_err(|e| e.to_string())?;
    let player: PlayerResponse =
        serde_json::from_str(&text).map_err(|_| "jawaban YouTube tidak bisa dibaca".to_string())?;

    let status = player
        .playability_status
        .as_ref()
        .and_then(|p| p.status.clone())
        .unwrap_or_default();
    if status != "OK" {
        let reason = player
            .playability_status
            .as_ref()
            .and_then(|p| p.reason.clone())
            .unwrap_or_default();
        let lower = reason.to_lowercase();
        if status == "LOGIN_REQUIRED"
            || lower.contains("bot")
            || lower.contains("login")
            || lower.contains("sign in")
        {
            return Err("YouTube meminta verifikasi (bukan bot) untuk video ini. Coba lagi nanti, coba video lain, atau unduh audionya lalu unggah sebagai berkas lokal.".to_string());
        }
        return Err(format!(
            "video YouTube tidak bisa diputar{}",
            if reason.is_empty() {
                String::new()
            } else {
                format!(": {}", reason)
            }
        ));
    }

    let details = player.video_details.clone().unwrap_or_default();
    let duration_s: u64 = details
        .length_seconds
        .as_deref()
        .unwrap_or("0")
        .parse()
        .unwrap_or(0);
    if duration_s > MAX_DURATION_S {
        return Err("video terlalu panjang (maksimal 15 menit)".to_string());
    }

    let title = details
        .title
        .clone()
        .unwrap_or_else(|| format!("YouTube {}", video_id));
    let author = details.author.clone().unwrap_or_default();

    let formats = player
        .streaming_data
        .as_ref()
        .and_then(|s| s.adaptive_formats.clone())
        .unwrap_or_default()
        .into_iter()
        .filter(|f| f.url.is_some())
        .filter(|f| {
            f.mime_type
                .as_deref()
                .unwrap_or("")
                .to_lowercase()
                .starts_with("audio/")
        })
        .filter_map(|f| {
            let cl: usize = f
                .content_length
                .as_deref()
                .unwrap_or("0")
                .parse()
                .unwrap_or(0);
            if cl == 0 || cl > MAX_AUDIO_BYTES {
                return None;
            }
            Some((f, cl))
        })
        .collect::<Vec<_>>();

    if formats.is_empty() {
        return Err("audio video ini tidak tersedia (mungkin video dibatasi atau live)".to_string());
    }

    let mut chosen: Option<(PlayerFormat, usize)> = None;
    for itag in PREFERRED_ITAGS.iter() {
        if let Some(f) = formats.iter().find(|(fmt, _)| fmt.itag == *itag) {
            chosen = Some(f.clone());
            break;
        }
    }
    if chosen.is_none() {
        let mut sorted = formats.clone();
        sorted.sort_by(|a, b| b.0.bitrate.unwrap_or(0).cmp(&a.0.bitrate.unwrap_or(0)));
        chosen = sorted.into_iter().next();
    }

    let (fmt, content_length) = chosen.unwrap();
    let stream_url = fmt.url.unwrap();
    let mime = fmt.mime_type.unwrap_or_else(|| "audio/mp4".to_string());
    let mime_clean = mime.split(';').next().unwrap_or(&mime).trim().to_string();

    let resp = client
        .get(&stream_url)
        .send()
        .await
        .map_err(|e| format!("gagal mengunduh audio YouTube ({}) ; coba lagi atau pakai berkas lokal", e))?;
    if !resp.status().is_success() {
        return Err(format!(
            "gagal mengunduh audio YouTube (HTTP {}) ; coba lagi atau pakai berkas lokal",
            resp.status()
        ));
    }
    let data = resp.bytes().await.map_err(|e| e.to_string())?;
    if data.len() > MAX_AUDIO_BYTES {
        return Err("audio YouTube terlalu besar".to_string());
    }

    let ext = if mime.to_lowercase().contains("mp4") {
        "m4a"
    } else if mime.to_lowercase().contains("webm") {
        "webm"
    } else if mime.to_lowercase().contains("ogg") {
        "ogg"
    } else {
        "audio"
    };

    let b64 = STANDARD.encode(&data);
    let file_name = format!("{}.{}", safe_file_name(&title), ext);

    let _ = content_length;

    Ok(YtAudioResult {
        video_id,
        title,
        author,
        mime: mime_clean,
        file_name,
        audio_base64: b64,
    })
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![fetch_youtube_audio])
        .run(tauri::generate_context!())
        .expect("error while running Neko Piano");
}