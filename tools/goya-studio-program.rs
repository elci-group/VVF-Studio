// Bounded, read-only native Program snapshot. No decoder or browser here.
use super::{read_scene_source, Path, SceneProject, Viewport};
use goya_layout::Rect;
use goya_runtime::Primitive;
use goya_wayland::{GoyaWindow, PixelRect, RgbaLayer};
use std::io::{self, Read};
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

fn receive(mut input: impl Read) -> Result<Picture, String> {
    let mut h = [0; 32];
    input.read_exact(&mut h).map_err(|_| "truncated Program header")?;
    if &h[..8] != b"VVPIC01\0" {
        return Err("invalid Program picture magic".into());
    }
    let revision = u64::from_le_bytes(h[8..16].try_into().unwrap());
    let tick = u64::from_le_bytes(h[16..24].try_into().unwrap());
    let width = u32::from_le_bytes(h[24..28].try_into().unwrap());
    let height = u32::from_le_bytes(h[28..32].try_into().unwrap());
    if width == 0 || width > MAX_PICTURE.0 || height == 0 || height > MAX_PICTURE.1 {
        return Err("invalid Program picture dimensions".into());
    }
    let mut rgba = vec![0; width as usize * height as usize * 4];
    input.read_exact(&mut rgba).map_err(|_| "truncated Program picture")?;
    if input.read(&mut [0]).map_err(|e| e.to_string())? != 0 {
        return Err("trailing Program picture bytes".into());
    }
    if rgba.chunks_exact(4).any(|p| p[3] != 255) {
        return Err("Program picture must be opaque RGBA8".into());
    }
    Ok(Picture { revision, tick, width, height, rgba })
}

fn draw(
    win: &mut GoyaWindow,
    source: &str,
    shot: &Picture,
) -> Result<(), String> {
    let (w, h) = win.size();
    if w > 4096 || h > 2160 { return Err("native Program viewport exceeds the display budget".into()); }
    let view = Viewport::new(f64::from(w), f64::from(h)).map_err(|e| e.to_string())?;
    let project = SceneProject::from_source(source.to_owned(), view).map_err(|e| e.to_string())?;
    let frame = project.frame();
    if frame.nodes.len() != 4 || !project.scene().interactions.is_empty()
        || frame.nodes.iter().any(|node| node.is_button || node.is_input)
    {
        return Err("expected a read-only Program GScene".into());
    }
    let status = format!("Snapshot   |   Revision {}   |   Frame {}", shot.revision, shot.tick);
    let mut pane = None;
    let (mut primitives, mut fills, mut fgs) = (Vec::new(), Vec::new(), Vec::new());
    for n in &frame.nodes {
        let r = n.rect;
        let rect = Rect { x: r.x, y: r.y, width: r.width, height: r.height };
        let item = match n.name.as_str() {
            "program_window" => Primitive::Panel(rect),
            "program_title" => Primitive::Text(rect, n.text.clone().ok_or("missing Program title")?),
            "program_status" => Primitive::Text(rect, status.clone()),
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
    let layer = RgbaLayer {
        x: pane.x + (pane.width as i32 - shot.width as i32).div_euclid(2),
        y: pane.y + (pane.height as i32 - shot.height as i32).div_euclid(2),
        width: shot.width, height: shot.height, stride: shot.width as usize * 4,
        rgba: &shot.rgba, clip: Some(pane),
    };
    win.present_composited(&primitives, &fills, &fgs, [230, 239, 249], [14, 20, 28], 3, Some(layer))
        .map_err(|e| e.to_string())
}

pub fn present(args: &[String]) -> Result<(), String> {
    let [file, frames] = args else {
        return Err("studio-program expects scene path and frame budget".into());
    };
    let frames = frames.parse::<u32>().ok().filter(|n| *n <= 600)
        .ok_or("invalid Program frame budget")?;
    let source = read_scene_source(Path::new(file))?;
    let shot = receive(io::stdin().lock())?;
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
            draw(&mut win, &source, &shot)?;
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
