// Bounded, read-only native Program snapshot. No decoder or browser here.
use super::{read_scene_source, BTreeMap, Path, SceneProject, Viewport};
use goya_executable::D1Value;
use goya_lang::{InteractionExpr, InteractionValue};
use goya_layout::Rect;
use goya_runtime::Primitive;
use goya_wayland::{GoyaWindow, KeySpecial, PixelRect, PlatformEvent, RgbaLayer};
use std::io::{self, Read, Write};
use std::time::Duration;

const WINDOW: (i32, i32) = (960, 640);
const MAX_PICTURE: (u32, u32) = (896, 504);

#[derive(Clone, Copy, PartialEq, Eq)]
enum Edit { Split, Undo, Redo }

impl Edit {
    const ACTIONS: [Self; 3] = [Self::Split, Self::Undo, Self::Redo];

    fn node(self) -> &'static str {
        match self { Self::Split => "program_split", Self::Undo => "program_undo", Self::Redo => "program_redo" }
    }
    fn request(self) -> &'static str {
        match self { Self::Split => "split", Self::Undo => "undo", Self::Redo => "redo" }
    }
    fn binding(self) -> &'static str {
        if self == Self::Split { "split_base" } else { self.request() }
    }
    fn notice(self, accepted: bool) -> &'static str {
        match (self, accepted) {
            (Self::Split, true) => "Split saved", (Self::Split, false) => "Split rejected",
            (Self::Undo, true) => "Undo saved", (Self::Undo, false) => "Undo rejected",
            (Self::Redo, true) => "Redo saved", (Self::Redo, false) => "Redo rejected",
        }
    }
}

struct Picture {
    revision: u64,
    tick: u64,
    width: u32,
    height: u32,
    rgba: Vec<u8>,
    spans: Vec<Span>,
}

#[derive(Clone, Copy)]
struct Span { start: u64, end: u64, track: u8 }

const MAX_SPANS: u32 = 10_000;

fn overview(mut input: impl Read, duration: u64) -> Result<Vec<Span>, String> {
    let mut count = [0; 4];
    input.read_exact(&mut count).map_err(|_| "truncated timeline count")?;
    let count = u32::from_le_bytes(count);
    if count == 0 || count > MAX_SPANS { return Err("invalid timeline count".into()); }
    let mut spans = Vec::with_capacity(count as usize);
    let mut base_end = 0;
    let mut greatest = 0;
    for _ in 0..count {
        let mut record = [0; 17];
        input.read_exact(&mut record).map_err(|_| "truncated timeline span")?;
        let start = u64::from_le_bytes(record[0..8].try_into().unwrap());
        let end = u64::from_le_bytes(record[8..16].try_into().unwrap());
        let track = record[16];
        if start >= end || end > duration || track > 31 || (track == 0 && start != base_end) {
            return Err("invalid timeline span".into());
        }
        if track == 0 { base_end = end; }
        greatest = greatest.max(end);
        spans.push(Span {start, end, track});
    }
    if greatest != duration { return Err("invalid timeline extent".into()); }
    Ok(spans)
}

fn seek(rect: &Rect, x: f64, y: f64, duration: u64) -> Option<u64> {
    if duration == 0 || !inside(rect, x, y) { return None; }
    let offset = ((x * 1000.0 - rect.x as f64).floor() as i64).min(rect.width - 1);
    Some((offset as u128 * duration as u128 / rect.width as u128) as u64)
}

fn bands(rect: Rect, shot: &Picture, duration: u64) -> Vec<(Rect, u32)> {
    let cols = (rect.width / 1000).clamp(1, 4096) as usize;
    let column = |tick| (tick as u128 * cols as u128 / duration as u128) as usize;
    let x = |i: usize| rect.x + i as i64 * rect.width / cols as i64;
    let mut upper = vec![0i32; cols + 1];
    let mut base = vec![0u8; cols];
    let mut shade = 1;
    for span in &shot.spans {
        let a = column(span.start);
        let b = column(span.end).max(a + 1).min(cols);
        if span.track == 0 { base[a..b].fill(shade); shade = 3 - shade; }
        else { upper[a] += 1; upper[b] -= 1; }
    }
    let mut depth = 0;
    let upper: Vec<_> = upper[..cols].iter().map(|n| { depth += n; u8::from(depth > 0) }).collect();
    let mut output = Vec::new();
    let make = |a, b, y, height| Rect { x: x(a), y, width: x(b) - x(a), height };
    let half = rect.height / 2;
    let pad = (half / 5).min(2500);
    for (row, colors, y) in [(&upper, [0, 0x7453a6, 0], rect.y),
                             (&base, [0, 0x267298, 0x3986af], rect.y + half)] {
        let mut a = 0;
        while a < cols {
            let color = row[a];
            let mut b = a + 1;
            while b < cols && row[b] == color { b += 1; }
            if color != 0 { output.push((make(a, b, y + pad, half - 2 * pad), colors[color as usize])); }
            a = b;
        }
    }
    let marker = column(shot.tick).min(cols - 1);
    output.push((make(marker, (marker + 2).min(cols), rect.y, rect.height), 0xffd681));
    output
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
        return Ok(Picture {revision, tick, width, height, rgba: Vec::new(), spans: Vec::new()});
    }
    if width == 0 || width > MAX_PICTURE.0 || height == 0 || height > MAX_PICTURE.1 {
        return Err("invalid Program picture dimensions".into());
    }
    let mut rgba = vec![0; width as usize * height as usize * 4];
    input.read_exact(&mut rgba).map_err(|_| "truncated Program picture")?;
    if rgba.chunks_exact(4).any(|p| p[3] != 255) {
        return Err("Program picture must be opaque RGBA8".into());
    }
    Ok(Picture { revision, tick, width, height, rgba, spans: Vec::new() })
}

type RenderedControls = (Vec<(Edit, Rect)>, Option<Rect>);

fn draw(
    win: &mut GoyaWindow,
    source: &str,
    shot: Option<&Picture>,
    status: &str,
    review: bool,
    edit: Option<(bool, bool, u64)>,
) -> Result<RenderedControls, String> {
    let (w, h) = win.size();
    if w > 4096 || h > 2160 { return Err("native Program viewport exceeds the display budget".into()); }
    let view = Viewport::new(f64::from(w), f64::from(h)).map_err(|e| e.to_string())?;
    let project = SceneProject::from_source(source.to_owned(), view).map_err(|e| e.to_string())?;
    let frame = project.frame();
    if frame.nodes.len() != (if edit.is_some() { 10 } else if review { 5 } else { 4 })
        || (edit.is_none() && !project.scene().interactions.is_empty())
        || frame.nodes.iter().any(|node| node.is_input || (node.is_button && edit.is_none()))
    {
        return Err("expected a read-only Program GScene".into());
    }
    let mut pane = None;
    let mut controls = Vec::new();
    let mut timeline = None;
    let (mut primitives, mut fills, mut fgs) = (Vec::new(), Vec::new(), Vec::new());
    for n in &frame.nodes {
        let r = n.rect;
        let rect = Rect { x: r.x, y: r.y, width: r.width, height: r.height };
        let mut fill = n.fill;
        let item = match n.name.as_str() {
            "program_window" => Primitive::Panel(rect),
            "program_title" => Primitive::Text(rect, n.text.clone().ok_or("missing Program title")?),
            "program_status" => Primitive::Text(rect, status.to_owned()),
            "program_keys" if review => Primitive::Text(rect, n.text.clone().ok_or("missing Program key legend")?),
            "timeline_legend" if edit.is_some() => Primitive::Text(rect, n.text.clone().ok_or("missing timeline legend")?),
            "timeline_overview" if edit.is_some() => {
                if r.x < 0 || r.y < 0 || r.width < 1000 || r.height < 4000
                    || r.x + r.width > i64::from(w) * 1000 || r.y + r.height > i64::from(h) * 1000
                    || timeline.replace(rect).is_some() {
                    return Err("invalid timeline pane".into());
                }
                Primitive::Panel(rect)
            }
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
            name if edit.is_some() && n.is_button => {
                let action = Edit::ACTIONS.into_iter().find(|op| op.node() == name)
                    .ok_or("unexpected native Program button")?;
                let (undo, redo, _) = edit.unwrap();
                let usable = shot.is_some() && match action {
                    Edit::Split => true, Edit::Undo => undo, Edit::Redo => redo,
                };
                if usable { controls.push((action, rect)); } else { fill = Some(0x26303c); }
                Primitive::Button(rect, n.text.clone().ok_or("missing Program edit label")?)
            }
            _ => return Err("unexpected native Program element".into()),
        };
        primitives.push(item);
        fills.push(fill);
        fgs.push(Some(0xe6eff9));
    }
    let pane = pane.ok_or("missing Program picture pane")?;
    if let Some((_, _, duration)) = edit {
        let bounds = timeline.ok_or("missing timeline pane")?;
        if bounds.y < i64::from(pane.y) * 1000 + i64::from(pane.height) * 1000 {
            return Err("timeline overlaps Program pane".into());
        }
        if let Some(picture) = shot {
            for (rect, color) in bands(bounds, picture, duration) {
                primitives.push(Primitive::Panel(rect));
                fills.push(Some(color));
                fgs.push(None);
            }
        }
    }
    let layer = shot.map(|shot| RgbaLayer {
        x: pane.x + (pane.width as i32 - shot.width as i32).div_euclid(2),
        y: pane.y + (pane.height as i32 - shot.height as i32).div_euclid(2),
        width: shot.width, height: shot.height, stride: shot.width as usize * 4,
        rgba: &shot.rgba, clip: Some(pane),
    });
    win.present_composited(&primitives, &fills, &fgs, [230, 239, 249], [14, 20, 28], 3, layer)
        .map_err(|e| e.to_string())?;
    Ok((controls, timeline))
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
            draw(&mut win, &source, Some(&shot), &status, false, None)?;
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

fn verify_split_scene(source: &str) -> Result<(), String> {
    let viewport = Viewport::new(f64::from(WINDOW.0), f64::from(WINDOW.1)).map_err(|e| e.to_string())?;
    let project = SceneProject::from_source(source.to_owned(), viewport).map_err(|e| e.to_string())?;
    let scene = project.scene();
    if scene.interactions.len() != 3
        || !project.compile_interactions().map_err(|e| e.to_string())?.d2().is_empty()
    {
        return Err("expected three native edit bindings without host effects".into());
    }
    let mut app = goya_sdk::D1Application::new(
        scene, BTreeMap::from([("command".to_owned(), D1Value::Text(String::new()))]),
    ).map_err(|e| e.to_string())?;
    for action in Edit::ACTIONS {
        let binding = scene.interactions.iter().find(|b| b.trigger_button == action.node())
            .ok_or("missing native edit button binding")?;
        let [assignment] = binding.assignments.as_slice() else {
            return Err("expected one native edit assignment".into());
        };
        if assignment.key != "command" || !binding.inputs.is_empty() || !binding.state_reads.is_empty()
            || !matches!(&assignment.value, InteractionExpr::Literal(InteractionValue::Text(_)))
        {
            return Err("native edit cannot request additional host effects".into());
        }
        app.dispatch(binding.authored_id.as_ref().ok_or("missing edit binding ID")?, BTreeMap::new())
            .map_err(|e| e.to_string())?;
        if !matches!(app.values().get("command"), Some(D1Value::Text(value)) if value == action.binding()) {
            return Err(format!("{} may only request {}", action.node(), action.binding()));
        }
    }
    Ok(())
}

fn inside(rect: &Rect, x: f64, y: f64) -> bool {
    let x = x * 1000.0;
    let y = y * 1000.0;
    x >= rect.x as f64 && y >= rect.y as f64
        && x < (rect.x + rect.width) as f64 && y < (rect.y + rect.height) as f64
}

/// A revision-pinned review: the host decodes, this window only runs input
/// and accepts replies for its current request.
pub fn review(args: &[String]) -> Result<(), String> {
    let [file, revision, first, end, mode] = args else {
        return Err("studio-program-review expects a scene and pinned range".into());
    };
    let as_index = |s: &str| s.parse::<u64>().ok().filter(|x| *x < (1 << 63))
        .ok_or("invalid Program review index");
    let (mut revision, mut tick, end) = (as_index(revision)?, as_index(first)?, as_index(end)?);
    let (smoke, edit) = match mode.as_str() {
        "test-step" => (true, false),
        "test-edit" => (true, true),
        "edit" => (false, true),
        "interactive" => (false, false),
        _ => return Err("invalid Program review mode".into()),
    };
    if tick >= end || (smoke && !edit && tick + 1 >= end) {
        return Err("invalid Program review range".into());
    }
    let source = read_scene_source(Path::new(file))?;
    if edit { verify_split_scene(&source)?; }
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
            let reply = receive_packet(&mut stdin, true).and_then(|mut picture| {
                if edit && picture.width > 0 { picture.spans = overview(&mut stdin, end)?; }
                Ok((u64::from_le_bytes(tag), picture))
            });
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
    let mut pending_edit: Option<Edit> = None;
    let mut edit_notice = "";
    let mut buttons = Vec::new();
    let mut timeline: Option<Rect> = None;
    let (mut undo, mut redo) = (0u64, 0u64);
    let deadline = std::time::Instant::now() + Duration::from_secs(20);
    while !win.close_requested() {
        win.pump(1);
        let mut dest = tick;
        let mut action = None;
        for event in win.poll() {
            match event {
                PlatformEvent::KeySpecial(KeySpecial::Escape) => return Ok(()),
                PlatformEvent::KeySpecial(KeySpecial::ArrowRight) if pending_edit.is_none() => dest = (dest + 1).min(end - 1),
                PlatformEvent::KeySpecial(KeySpecial::ArrowLeft) if pending_edit.is_none() => dest = dest.saturating_sub(1),
                PlatformEvent::PointerPress(x, y) if edit && last_size == win.size() => {
                    if pending_edit.is_none() && picture.is_some() && last_report == serial {
                        if let Some(frame) = timeline.as_ref().and_then(|r| seek(r, x, y, end)) {
                            dest = frame;
                            action = None;
                            continue;
                        }
                    }
                    action = buttons.iter().find(|(_, button)| inside(button, x, y)).map(|(op, _)| *op);
                },
                _ => {}
            }
        }
        if smoke && last_report == serial {
            if edit {
                action = match serial { 1 => Some(Edit::Split), 2 => Some(Edit::Undo), 3 => Some(Edit::Redo), _ => None };
                if serial == 4 && tick != 0 {
                    let bounds = timeline.as_ref().ok_or("missing committed timeline")?;
                    dest = seek(bounds, bounds.x as f64 / 1000.0 + 0.001,
                                (bounds.y + bounds.height / 2) as f64 / 1000.0, end)
                        .ok_or("timeline seek failed")?;
                    if dest != 0 { return Err("timeline seek expected frame zero".into()); }
                }
                if let Some(op) = action {
                    if !buttons.iter().any(|(shown, _)| *shown == op) { return Err("required test edit is unavailable".into()); }
                }
            } else if !did_smoke_step {
                dest = tick + 1;
                did_smoke_step = true;
            }
        }
        let action = action.filter(|_| pending_edit.is_none() && dest == tick && picture.is_some() && last_report == serial);
        if dest != tick || action.is_some() {
            serial = serial.checked_add(1).filter(|x| *x < (1 << 63)).ok_or("Program request overflow")?;
            tick = dest;
            pending_edit = action;
            edit_notice = "";
            picture = None;
            unavailable = false;
            dirty = true;
            let request = action.map_or("request", Edit::request);
            println!("studio-review {request} {serial} {tick}");
            io::stdout().flush().map_err(|e| e.to_string())?;
        }
        match replies.try_recv() {
            Ok(Ok((token, value))) => {
                if token == serial && value.tick == tick
                    && (value.revision == revision || (pending_edit.is_some() && value.revision == revision + 1)) {
                    if let Some(op) = pending_edit.take() {
                        let accepted = value.revision != revision;
                        edit_notice = op.notice(accepted);
                        if accepted {
                            match op {
                                Edit::Split => { undo += 1; redo = 0; }
                                Edit::Undo => { undo = undo.saturating_sub(1); redo += 1; }
                                Edit::Redo => { redo = redo.saturating_sub(1); undo += 1; }
                            }
                        }
                        revision = value.revision;
                    }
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
            let status = format!("Revision {revision}   |   {state} {tick}   {edit_notice}");
            let (next_buttons, next_timeline) = draw(&mut win, &source, picture.as_ref(), &status, true,
                           edit.then_some((undo > 0, redo > 0, end)))?;
            if win.frame_committed() {
                dirty = false;
                last_size = size;
                buttons = next_buttons;
                timeline = next_timeline;
                if let Some(shot) = &picture {
                    if last_report != serial {
                        last_report = serial;
                        if edit {
                            let base = shot.spans.iter().filter(|s| s.track == 0).count();
                            println!("studio-review: timeline revision {revision} base {base} upper {}", shot.spans.len() - base);
                        }
                        println!("studio-review: committed revision {revision} frame {tick} ({}x{} RGBA8)", shot.width, shot.height);
                    }
                    if smoke && ((edit && serial == 5) || (!edit && did_smoke_step)) {
                        win.pump(1);
                        return Ok(());
                    }
                }
            }
        }
        if smoke && std::time::Instant::now() > deadline {
            return Err("timed out waiting for native Program qualification".into());
        }
        std::thread::sleep(Duration::from_millis(25));
    }
    Ok(())
}
