// Bounded, read-only native Program snapshot. No decoder or browser here.
use super::{read_scene_source, Path, SceneProject, Viewport};
use goya_layout::Rect;
use goya_runtime::Primitive;
use goya_wayland::{GoyaWindow, KeySpecial, PixelRect, PlatformEvent, RgbaLayer};
use std::io::{self, Read, Write};
use std::time::Duration;

const WINDOW: (i32, i32) = (960, 640);
const MAX_PICTURE: (u32, u32) = (896, 504);

struct Picture {
    revision: u64,
    tick: u64,
    width: u32,
    height: u32,
    rgba: Vec<u8>,
}

fn receive_packet(mut input: impl Read, allow_empty: bool) -> Result<Picture, String> {
    let mut h = [0; 32];
    input.read_exact(&mut h).map_err(|_| "truncated Program header")?;
    if &h[..8] != b"VVPIC01\0" {
        return Err("invalid Program picture magic".into());
    }
    let revision = u64::from_le_bytes(h[8..16].try_into().unwrap());
    let tick = u64::from_le_bytes(h[16..24].try_into().unwrap());
    let width = u32::from_le_bytes(h[24..28].try_into().unwrap());
    let height = u32::from_le_bytes(h[28..32].try_into().unwrap());
    if allow_empty && width == 0 && height == 0 {
        return Ok(Picture {revision, tick, width, height, rgba: Vec::new()});
    }
    if width == 0 || width > MAX_PICTURE.0 || height == 0 || height > MAX_PICTURE.1 {
        return Err("invalid Program picture dimensions".into());
    }
    let mut rgba = vec![0; width as usize * height as usize * 4];
    input.read_exact(&mut rgba).map_err(|_| "truncated Program picture")?;
    if rgba.chunks_exact(4).any(|p| p[3] != 255) {
        return Err("Program picture must be opaque RGBA8".into());
    }
    Ok(Picture { revision, tick, width, height, rgba })
}

fn draw(
    win: &mut GoyaWindow,
    source: &str,
    shot: Option<&Picture>,
    status: &str,
    review: bool,
) -> Result<(), String> {
    let (w, h) = win.size();
    if w > 4096 || h > 2160 { return Err("native Program viewport exceeds the display budget".into()); }
    let view = Viewport::new(f64::from(w), f64::from(h)).map_err(|e| e.to_string())?;
    let project = SceneProject::from_source(source.to_owned(), view).map_err(|e| e.to_string())?;
    let frame = project.frame();
    if frame.nodes.len() != (if review { 5 } else { 4 }) || !project.scene().interactions.is_empty()
        || frame.nodes.iter().any(|node| node.is_button || node.is_input)
    {
        return Err("expected a read-only Program GScene".into());
    }
    let mut pane = None;
    let (mut primitives, mut fills, mut fgs) = (Vec::new(), Vec::new(), Vec::new());
    for n in &frame.nodes {
        let r = n.rect;
        let rect = Rect { x: r.x, y: r.y, width: r.width, height: r.height };
        let item = match n.name.as_str() {
            "program_window" => Primitive::Panel(rect),
            "program_title" => Primitive::Text(rect, n.text.clone().ok_or("missing Program title")?),
            "program_status" => Primitive::Text(rect, status.to_owned()),
            "program_keys" if review => Primitive::Text(rect, n.text.clone().ok_or("missing Program key legend")?),
            "program_picture" => {
                let x = (r.x + 999) / 1000;
                let y = (r.y + 999) / 1000;
                let right = (r.x + r.width) / 1000;
                let bottom = (r.y + r.height) / 1000;
                if x < 0 || y < 0 || right > i64::from(w) || bottom > i64::from(h)
                    || right <= x || bottom <= y
                {
                    return Err("Program pane is outside the window".into());
                }
                if pane.replace(PixelRect {
                    x: x as i32, y: y as i32,
                    width: (right - x) as u32, height: (bottom - y) as u32,
                }).is_some() {
                    return Err("duplicate Program picture pane".into());
                }
                Primitive::Panel(rect)
            }
            _ => return Err("unexpected native Program element".into()),
        };
        primitives.push(item);
        fills.push(n.fill);
        fgs.push(Some(0xe6eff9));
    }
    let pane = pane.ok_or("missing Program picture pane")?;
    let layer = shot.map(|shot| RgbaLayer {
        x: pane.x + (pane.width as i32 - shot.width as i32).div_euclid(2),
        y: pane.y + (pane.height as i32 - shot.height as i32).div_euclid(2),
        width: shot.width, height: shot.height, stride: shot.width as usize * 4,
        rgba: &shot.rgba, clip: Some(pane),
    });
    win.present_composited(&primitives, &fills, &fgs, [230, 239, 249], [14, 20, 28], 3, layer)
        .map_err(|e| e.to_string())
}

pub fn present(args: &[String]) -> Result<(), String> {
    let [file, frames] = args else {
        return Err("studio-program expects scene path and frame budget".into());
    };
    let frames = frames.parse::<u32>().ok().filter(|n| *n <= 600)
        .ok_or("invalid Program frame budget")?;
    let source = read_scene_source(Path::new(file))?;
    let mut stdin = io::stdin().lock();
    let shot = receive_packet(&mut stdin, false)?;
    if stdin.read(&mut [0]).map_err(|e| e.to_string())? != 0 {
        return Err("trailing Program picture bytes".into());
    }
    drop(stdin);
    let status = format!("Snapshot   |   Revision {}   |   Frame {}", shot.revision, shot.tick);
    let mut win = GoyaWindow::create("VVF Studio | Program snapshot", WINDOW.0, WINDOW.1)
        .map_err(|e| format!("native Wayland display unavailable: {e}"))?;
    let mut previous_size = (0, 0);
    let mut shown = 0;
    let first_deadline = std::time::Instant::now() + Duration::from_secs(3);
    while !win.close_requested() && (frames == 0 || shown < frames) {
        win.pump(1);
        win.poll();
        let size = win.size();
        if size != previous_size || (frames != 0 && shown < frames) {
            draw(&mut win, &source, Some(&shot), &status, false)?;
            if win.frame_committed() {
                if shown == 0 {
                    println!("studio-program: committed revision {} frame {} ({}x{} RGBA8)",
                             shot.revision, shot.tick, shot.width, shot.height);
                }
                shown += 1;
                previous_size = size;
            }
        }
        if shown == 0 && std::time::Instant::now() > first_deadline {
            return Err("no Wayland Program buffer committed".into());
        }
        std::thread::sleep(Duration::from_millis(if frames == 0 && shown > 0 { 80 } else { 20 }));
    }
    // Flush and dispatch once more before the short qualification window exits.
    win.pump(1);
    if shown == 0 {
        return Err("Program closed before a buffer was committed".into());
    }
    Ok(())
}

/// A revision-pinned review: the host decodes, this window only runs input
/// and accepts replies for its current request.
pub fn review(args: &[String]) -> Result<(), String> {
    let [file, revision, first, end, mode] = args else {
        return Err("studio-program-review expects a scene and pinned range".into());
    };
    let as_index = |s: &str| s.parse::<u64>().ok().filter(|x| *x < (1 << 63))
        .ok_or("invalid Program review index");
    let (revision, mut tick, end) = (as_index(revision)?, as_index(first)?, as_index(end)?);
    let smoke = match mode.as_str() {
        "test-step" => true,
        "interactive" => false,
        _ => return Err("invalid Program review mode".into()),
    };
    if tick >= end || (smoke && tick + 1 >= end) {
        return Err("invalid Program review range".into());
    }
    let source = read_scene_source(Path::new(file))?;
    let mut win = GoyaWindow::create("VVF Studio | Program review", WINDOW.0, WINDOW.1)
        .map_err(|e| format!("native Wayland display unavailable: {e}"))?;
    let (send, replies) = std::sync::mpsc::sync_channel(1);
    std::thread::spawn(move || {
        let mut stdin = io::stdin().lock();
        loop {
            let mut tag = [0; 8];
            if stdin.read_exact(&mut tag).is_err() {
                break;
            }
            let reply = receive_packet(&mut stdin, true).map(|picture| (u64::from_le_bytes(tag), picture));
            let bad = reply.is_err();
            if send.send(reply).is_err() || bad {
                break;
            }
        }
    });
    let mut serial = 1u64;
    println!("studio-review request {serial} {tick}");
    io::stdout().flush().map_err(|e| e.to_string())?;
    let mut picture = None;
    let mut unavailable = false;
    let mut dirty = true;
    let mut last_size = (0,0);
    let mut last_report = 0;
    let mut did_smoke_step = false;
    let deadline = std::time::Instant::now() + Duration::from_secs(20);
    while !win.close_requested() {
        win.pump(1);
        let mut dest = tick;
        for event in win.poll() {
            match event {
                PlatformEvent::KeySpecial(KeySpecial::Escape) => return Ok(()),
                PlatformEvent::KeySpecial(KeySpecial::ArrowRight) => dest = (dest + 1).min(end - 1),
                PlatformEvent::KeySpecial(KeySpecial::ArrowLeft) => dest = dest.saturating_sub(1),
                _ => {}
            }
        }
        if smoke && last_report == 1 && !did_smoke_step {
            // Exercise the same state transition as the Right key. This is a
            // compositor smoke test, not an injected hardware key event.
            dest = tick + 1;
            did_smoke_step = true;
        }
        if dest != tick {
            serial = serial.checked_add(1).filter(|x| *x < (1 << 63)).ok_or("Program request overflow")?;
            tick = dest;
            picture = None;
            unavailable = false;
            dirty = true;
            println!("studio-review request {serial} {tick}");
            io::stdout().flush().map_err(|e| e.to_string())?;
        }
        match replies.try_recv() {
            Ok(Ok((token, value))) => {
                if token == serial && value.revision == revision && value.tick == tick {
                    unavailable = value.rgba.is_empty();
                    picture = (!unavailable).then_some(value);
                    dirty = true;
                }
            }
            Ok(Err(e)) => return Err(e),
            Err(std::sync::mpsc::TryRecvError::Disconnected) => return Err("Program review host closed".into()),
            Err(std::sync::mpsc::TryRecvError::Empty) => {}
        }
        let size = win.size();
        if dirty || size != last_size {
            let state = if picture.is_some() {"Frame"} else if unavailable {"Unavailable"} else {"Loading"};
            let status = format!("Revision {revision}   |   {state} {tick}");
            draw(&mut win, &source, picture.as_ref(), &status, true)?;
            if win.frame_committed() {
                dirty = false;
                last_size = size;
                if let Some(shot) = &picture {
                    if last_report != serial {
                        last_report = serial;
                        println!("studio-review: committed revision {revision} frame {tick} ({}x{} RGBA8)", shot.width, shot.height);
                    }
                    if smoke && did_smoke_step {
                        win.pump(1);
                        return Ok(());
                    }
                }
            }
        }
        if smoke && std::time::Instant::now() > deadline {
            return Err("timed out waiting for two Program review frames".into());
        }
        std::thread::sleep(Duration::from_millis(25));
    }
    Ok(())
}
