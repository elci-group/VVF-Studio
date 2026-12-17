// Studio's bounded GY-LANG layout + input-free D1 command projection.
use super::{read_scene_source, BTreeMap, Path, SceneCell, SceneProject, Viewport};
use goya_executable::D1Value;
use goya_lang::{Anchor, InteractionExpr, InteractionValue, StateLifetime};
use std::fmt::Write as _;
use std::collections::BTreeSet;

// JSON strings are escaped without adding a runtime dependency to Goya.
fn quoted(value: Option<&str>) -> String {
    let Some(value) = value else { return "null".into() };
    let mut out = String::with_capacity(value.len() + 2);
    out.push('"');
    for c in value.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{0}'..='\u{1f}' => write!(out, "\\u{:04x}", c as u32).unwrap(),
            _ => out.push(c),
        }
    }
    out.push('"');
    out
}

fn authored<'a>(
    cell: &'a SceneCell,
    out: &mut BTreeMap<&'a str, (&'a SceneCell, usize)>,
    depth: usize,
) -> Result<(), String> {
    if depth > 32 || out.len() >= 512 || cell.scroll {
        return Err("Studio scene exceeds layout bounds or uses unsupported scroll".into());
    }
    if out.insert(&cell.name, (cell, depth)).is_some() {
        return Err(format!("duplicate Studio cell '{}'", cell.name));
    }
    if cell.iden.as_ref().is_some_and(|i| {
        i.label.trim().is_empty() || i.label.len() > 512 ||
            i.label.chars().any(char::is_control) || !i.reserved.is_empty()
    }) {
        return Err(format!("unsupported accessible identity on '{}'", cell.name));
    }
    for child in &cell.children {
        authored(child, out, depth + 1)?;
    }
    Ok(())
}

pub fn project(args: &[String]) -> Result<(), String> {
    if args.len() != 3 {
        return Err("studio-editorial expects scene path, width, height".into());
    }
    let point = |value: &str| {
        value.parse::<u32>().ok().filter(|n| (1..=4096).contains(n))
            .map(f64::from).ok_or_else(|| "invalid Studio viewport".to_owned())
    };
    let (width, height) = (point(&args[1])?, point(&args[2])?);
    let viewport = Viewport::new(width, height).map_err(|e| e.to_string())?;
    let source = read_scene_source(Path::new(&args[0]))?;
    let declarations = goya_lang::parse_with_source_map(&source).map_err(|e| e.to_string())?;
    let state = declarations.declarations.state.as_ref().map(|(keys, _)| keys.as_slice());
    if !matches!(state, Some([state]) if state.key == "command"
        && state.initial == InteractionValue::Text(String::new())
        && state.lifetime == StateLifetime::Session)
    {
        return Err("Studio requires exactly one empty session command slot".into());
    }
    let project = SceneProject::from_source(source, viewport).map_err(|e| e.to_string())?;
    let scene = project.scene();
    let mut cells = BTreeMap::new();
    authored(&scene.root, &mut cells, 0)?;
    let compiled = project.compile_interactions().map_err(|e| e.to_string())?;
    if !compiled.d2().is_empty() {
        return Err("Studio scenes cannot request effects".into());
    }
    let mut app = goya_sdk::D1Application::new(
        scene, BTreeMap::from([("command".to_owned(), D1Value::Text(String::new()))]),
    ).map_err(|e| e.to_string())?;
    let mut actions = BTreeMap::new();
    for declaration in &scene.interactions {
        let [assignment] = declaration.assignments.as_slice() else {
            return Err("Studio binding requires one assignment".into());
        };
        if assignment.key != "command" || !declaration.inputs.is_empty()
            || !declaration.state_reads.is_empty()
            || !matches!(&assignment.value, InteractionExpr::Literal(InteractionValue::Text(_)))
        {
            return Err("Studio binding must select one constant host command".into());
        }
        let id = declaration.authored_id.as_ref().ok_or("missing Studio action identity")?;
        app.dispatch(id, BTreeMap::new()).map_err(|e| e.to_string())?;
        let Some(D1Value::Text(action)) = app.values().get("command") else {
            return Err("Goya returned a non-text host command".into());
        };
        if action.is_empty() || action.len() > 64 || actions.insert(&declaration.trigger_button, action.clone()).is_some() {
            return Err("Studio binding is empty, too long or ambiguous".into());
        }
    }
    let frame = project.frame();
    let rects: BTreeMap<_, _> = frame.nodes.iter().map(|node| (node.name.as_str(), node.rect)).collect();
    let mut used_ids = BTreeSet::new();
    let mut out = Vec::new();
    for node in &frame.nodes {
        let (cell, depth) = cells[node.name.as_str()];
        let r = node.rect;
        let parent = node.parent.as_deref().and_then(|key| rects.get(key));
        let (pw, ph) = parent.map_or((width * 1000.0, height * 1000.0),
                                     |p| (p.width as f64, p.height as f64));
        let nominal = cell.extent_p.map(|e| (e.x * pw, e.y * ph))
            .or_else(|| cell.extent.map(|e| (e.x * 1000.0, e.y * 1000.0)));
        if r.width < 1 || r.height < 1 ||
            nominal.is_some_and(|(w, h)| (w - r.width as f64).abs() > 1.0 ||
                                          (h - r.height as f64).abs() > 1.0)
        {
            return Err(format!("Studio scene element '{}' is clipped or empty", node.name));
        }
        let identity = cell.authored_id.as_deref().unwrap_or(node.name.as_str());
        if !used_ids.insert(identity) {
            return Err(format!("duplicate authored Studio identity '{identity}'"));
        }
        let action = actions.get(&node.name);
        if node.is_button != action.is_some() {
            return Err(format!("Studio button '{}' has no D1 binding", node.name));
        }
        let rgb = |component: Option<u32>| component.map(|c| format!("#{c:06x}"));
        let label = cell.iden.as_ref().map(|i| &i.label);
        if node.is_input && label.is_none() {
            return Err(format!("Studio input '{}' needs a GScene label", node.name));
        }
        let kind = if node.is_button { "button" } else if node.is_input { "input" } else { "cell" };
        let align = match node.anchor { Anchor::Start => "start", Anchor::Middle => "middle", Anchor::End => "end" };
        out.push(format!(concat!(
            "{{\"id\":{},\"semantic_id\":{},\"depth\":{},\"kind\":\"{}\",",
            "\"action\":{},\"label\":{},\"hint\":{},\"text\":{},",
            "\"x\":{},\"y\":{},\"w\":{},\"h\":{},\"size\":{},",
            "\"fill\":{},\"stroke\":{},\"align\":\"{}\"}}"),
            quoted(Some(&node.name)), quoted(Some(identity)), depth, kind,
            quoted(action.map(String::as_str)), quoted(label.map(String::as_str)),
            quoted(cell.iden.as_ref().and_then(|i| i.hint.as_deref())),
            quoted(Some(node.text.as_deref().or(node.placeholder.as_deref()).unwrap_or(""))),
            r.x as f64 / 1000.0, r.y as f64 / 1000.0, r.width as f64 / 1000.0,
            r.height as f64 / 1000.0, node.text_size_mp.unwrap_or(14000) as f64 / 1000.0,
            quoted(rgb(node.fill).as_deref()), quoted(rgb(node.stroke).as_deref()), align));
    }
    println!("{{\"schema\":\"goya.studio.editorial/1\",\"ontology\":{},\"nodes\":[{}]}}",
             quoted(Some(&scene.name)), out.join(","));
    Ok(())
}
