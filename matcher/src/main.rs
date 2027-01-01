//! Pairs the lines of two subtitles by what they mean. Started by app.py, and stops when that closes its input.
//! matcher <folder from prepare.py>, then one JSON job a line: {"top": text, "bottom": text} of two .srt files.
//! Each gets one line back: {"cues": [[start, end, top, bottom]...], "paired": 0.8, "on": "card", "seconds": 5.1},
//! {"refused": why} when the two don't belong together, or {"error": why}.
mod load;
mod matching;
mod model;
use anyhow::Result;
use serde_json::{json, Value};
use std::{io::{BufRead, Write}, time::Instant};

fn job(line: &str, model: &mut model::Model) -> Result<Value> {
    let t = Instant::now();
    let j: Value = serde_json::from_str(line)?;
    let text = |k: &str| j[k].as_str().ok_or_else(|| anyhow::anyhow!("no {k}"));
    let (top, bottom) = (load::open(text("top")?), load::open(text("bottom")?));
    model.again();
    let mut memory = matching::Memory::new(model);
    let cues = match matching::merge(top, bottom, &mut memory)? {
        Ok(c) => c,
        Err(why) => return Ok(json!({"refused": why, "seconds": t.elapsed().as_secs_f64()})),
    };
    let asked = memory.asked;
    Ok(json!({
        "paired": cues.iter().filter(|c| !c.a.is_empty() && !c.b.is_empty()).count() as f64 / cues.len().max(1) as f64,
        "cues": cues.iter().map(|c| json!([c.start, c.end, load::tags(&c.a), load::tags(&c.b)])).collect::<Vec<_>>(),
        "on": if model.on_card() { "card" } else { "processor" }, "asked": asked, "seconds": t.elapsed().as_secs_f64(),
    }))
}

fn main() -> Result<()> {
    let dir = std::env::args().nth(1).expect("the model's folder");
    let mut model = model::Model::open(dir.as_ref(), std::env::var("USE_GPU").as_deref() != Ok("false"))?;
    for line in std::io::stdin().lock().lines() {
        let out = job(&line?, &mut model).unwrap_or_else(|e| json!({"error": format!("{e:#}")}));
        let mut o = std::io::stdout().lock();
        writeln!(o, "{out}")?;
        o.flush()?;
    }
    Ok(())
}
