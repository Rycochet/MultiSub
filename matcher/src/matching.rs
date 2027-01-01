//! The SYNCED mode of DuoSubs 1.2.0 (Apache 2.0, CK-Explorer), step by step, and fastdtw 0.3.4 (MIT).
use crate::load::{File, Sub};
use anyhow::{bail, Result};
use std::collections::{HashMap, HashSet};

pub type Vector = Vec<f32>;
pub trait Engine { fn embed(&mut self, texts: &[String]) -> Result<Vec<Vector>>; }

/// Remembers answers, like the service does.
pub struct Memory<'a> { engine: &'a mut dyn Engine, known: HashMap<String, Vector>, pub asked: usize }
impl<'a> Memory<'a> {
    pub fn new(engine: &'a mut dyn Engine) -> Self { Memory { engine, known: HashMap::new(), asked: 0 } }
    pub fn all(&mut self, texts: &[String]) -> Result<Vec<Vector>> {
        let mut seen = HashSet::new();
        let mut new: Vec<String> = texts.iter().filter(|t| !self.known.contains_key(*t) && seen.insert(*t)).cloned().collect();
        new.sort_by_key(|t| std::cmp::Reverse(t.chars().count()));
        for part in new.chunks(32) {
            for (k, v) in part.iter().zip(self.engine.embed(part)?) { self.known.insert(k.clone(), v); }
        }
        self.asked += new.len();
        Ok(texts.iter().map(|t| self.known[t].clone()).collect())
    }
}

/// Take out the lines that overlap nothing in the other file.
fn alone(subs: &[Sub], other: &[Sub]) -> (Vec<Sub>, Vec<Sub>) {
    let (mut j, mut keep, mut out) = (0, vec![], vec![]);
    for s in subs {
        while j < other.len() && other[j].end <= s.start { j += 1; }
        let hit = j < other.len() && other[j].start < s.end && other[j].end > s.start;
        if hit { keep.push(s.clone()) } else { out.push(s.clone()) }
    }
    (keep, out)
}

fn renumber(subs: &mut [Sub], tokens: &[String]) -> Vec<String> {
    let mut out = vec![];
    for s in subs { let n = out.len(); out.extend_from_slice(&tokens[s.first.0..s.first.1]); s.first = (n, out.len()); }
    out
}

fn distance(a: &[f64], b: &[f64]) -> f64 {
    let (mut ab, mut aa, mut bb) = (0.0, 0.0, 0.0);
    for (x, y) in a.iter().zip(b) { ab += x * y; aa += x * x; bb += y * y; }
    (1.0 - ab / (aa * bb).sqrt()).clamp(0.0, 2.0)
}

fn dtw(x: &[Vec<f64>], y: &[Vec<f64>], window: &[(usize, usize)]) -> Vec<(usize, usize)> {
    let mut d: HashMap<(usize, usize), (f64, usize, usize)> = HashMap::with_capacity(window.len() + 1);
    d.insert((0, 0), (0.0, 0, 0));
    for &(i, j) in window {
        let (i, j) = (i + 1, j + 1);
        let c = distance(&x[i - 1], &y[j - 1]);
        let get = |k: (usize, usize)| d.get(&k).map_or(f64::INFINITY, |v| v.0);
        let mut best = (get((i - 1, j)) + c, i - 1, j); // The first of equals wins, as in Python's min()
        for o in [(get((i, j - 1)) + c, i, j - 1), (get((i - 1, j - 1)) + c, i - 1, j - 1)] { if o.0 < best.0 { best = o; } }
        d.insert((i, j), best);
    }
    let (mut i, mut j, mut path) = (x.len(), y.len(), vec![]);
    while !(i == 0 && j == 0) { path.push((i - 1, j - 1)); let p = d[&(i, j)]; i = p.1; j = p.2; }
    path.reverse();
    path
}

fn fastdtw(x: &[Vec<f64>], y: &[Vec<f64>]) -> Vec<(usize, usize)> {
    if x.len() < 3 || y.len() < 3 {
        let all: Vec<_> = (0..x.len()).flat_map(|i| (0..y.len()).map(move |j| (i, j))).collect();
        return dtw(x, y, &all);
    }
    let half = |v: &[Vec<f64>]| -> Vec<Vec<f64>> { v.chunks_exact(2).map(|p| p[0].iter().zip(&p[1]).map(|(a, b)| (a + b) / 2.0).collect()).collect() };
    let mut near = HashSet::new();
    for (i, j) in fastdtw(&half(x), &half(y)) { for a in -1..=1i64 { for b in -1..=1i64 { near.insert((i as i64 + a, j as i64 + b)); } } }
    let (mut window, mut start) = (vec![], 0);
    for i in 0..x.len() as i64 {
        let mut first = None;
        for j in start..y.len() as i64 {
            if near.contains(&(i / 2, j / 2)) { window.push((i as usize, j as usize)); first.get_or_insert(j); } else if first.is_some() { break; }
        }
        start = first.expect("a gap in the window");
    }
    dtw(x, y, &window)
}

pub fn dot(a: &[f32], b: &[f32]) -> f32 {
    let mut s = [0f32; 16];
    for (x, y) in a.chunks_exact(16).zip(b.chunks_exact(16)) { for k in 0..16 { s[k] += x[k] * y[k]; } }
    s.iter().sum()
}

const MOST: usize = 1000;

pub struct Cue { pub start: i64, pub end: i64, pub a: String, pub b: String }

/// The inner error is a refusal: the two files don't belong together.
pub fn merge(top: File, bottom: File, memory: &mut Memory) -> Result<Result<Vec<Cue>, String>> {
    let (mut one, lone_a) = alone(&top.subs, &bottom.subs);
    // DuoSubs compares the second file with what is left of the first
    let (mut two, lone_b) = alone(&bottom.subs, &one);
    let (first, second) = (renumber(&mut one, &top.tokens), renumber(&mut two, &bottom.tokens));
    if first.is_empty() || second.is_empty() { return Ok(Err("nothing overlaps".into())); }
    let wide = |v: Vec<Vector>| -> Vec<Vec<f64>> { v.into_iter().map(|x| x.into_iter().map(f64::from).collect()).collect() };
    let path = fastdtw(&wide(memory.all(&first)?), &wide(memory.all(&second)?));
    let mut at = 0;
    for s in one.iter_mut() {
        while s.first.0 < path[at].0 { at += 1; }
        let (mut lo, mut hi) = (usize::MAX, 0);
        while at < path.len() && s.first.1 > path[at].0 { lo = lo.min(path[at].1); hi = hi.max(path[at].1 + 1); at += 1; }
        if lo == usize::MAX { bail!("a cue without text"); }
        s.second = (lo, hi);
    }
    for window in [3, 2] {
        let mut from = 0;
        for n in 0..one.len() {
            let to = if n + 1 < one.len() {
                let part = &one[n..(n + window).min(one.len())];
                let end = part.iter().map(|s| s.second.0.max(s.second.1)).max().unwrap();
                let weight = (part.len() - 1) as f32;
                let plain = |s: &Sub| s.a.replace("\\N", " ");
                let join = |t: &[String]| t.join(" ").replace("\\N", "");
                let places: Vec<usize> = (from..=end).collect();
                if places.is_empty() { bail!("an empty window"); }
                // Only happens when the files are not for the same video, and then it can take hours
                if places.len() > MOST { return Ok(Err(format!("one cue has {} places to try", places.len()))); }
                // DuoSubs asks these in four goes. Together is the same questions in fewer calls
                let mut ask = vec![plain(&part[0]), part[1..].iter().map(plain).collect::<Vec<_>>().join(" ")];
                ask.extend(places.iter().map(|&i| join(&second[from..i])));
                ask.extend(places.iter().map(|&i| join(&second[i..end])));
                let v = memory.all(&ask)?;
                let k = places.len();
                let mut best = (f32::NEG_INFINITY, 0);
                for i in 0..k {
                    let score = dot(&v[0], &v[2 + i]) + dot(&v[1], &v[2 + k + i]) * weight;
                    if score > best.0 { best = (score, i); }
                }
                from + best.1
            } else {
                memory.all(&[one[n].a.clone(), second[from..].join(" ").replace("\\N", "")])?;
                second.len()
            };
            one[n].second = (from, to);
            one[n].b = second[from..to].join(" ");
            from = to;
        }
        one.sort_by_key(|s| s.start);
    }
    one.extend(lone_a);
    one.extend(lone_b.into_iter().map(|s| Sub { b: s.a, a: String::new(), ..s }));
    one.sort_by_key(|s| s.start);
    let tidy = |t: &str| t.replace("\\N", " ").split_whitespace().collect::<Vec<_>>().join(" ");
    Ok(Ok(one.into_iter().map(|s| Cue { start: s.start, end: s.end, a: tidy(&s.a), b: tidy(&s.b) }).filter(|c| !(c.a.is_empty() && c.b.is_empty())).collect()))
}

#[cfg(test)]
mod tests {
    use super::*;
    /// Counts letters, so texts with the same letters are alike
    struct Letters;
    impl Engine for Letters {
        fn embed(&mut self, texts: &[String]) -> Result<Vec<Vector>> {
            Ok(texts.iter().map(|t| {
                let mut v = vec![0.01; 32];
                for c in t.to_lowercase().bytes().filter(u8::is_ascii_lowercase) { v[(c - b'a') as usize] += 1.0; }
                let n = dot(&v, &v).sqrt();
                v.iter().map(|x| x / n).collect()
            }).collect())
        }
    }
    fn srt(c: &[(i64, i64, &str)]) -> File {
        let t = |s: i64| format!("00:{:02}:{:02},000", s / 60, s % 60);
        crate::load::open(&c.iter().enumerate().map(|(i, (a, b, x))| format!("{}\n{} --> {}\n{x}\n\n", i + 1, t(*a), t(*b))).collect::<String>())
    }
    fn lines(a: &[(i64, i64, &str)], b: &[(i64, i64, &str)]) -> Result<Vec<(String, String)>, String> {
        merge(srt(a), srt(b), &mut Memory::new(&mut Letters)).unwrap().map(|c| c.into_iter().map(|c| (c.a, c.b)).collect())
    }
    #[test]
    fn pairs_by_meaning_and_keeps_lone_lines() {
        let got = lines(&[(1, 4, "bbb."), (4, 8, "ccc."), (8, 12, "zzz."), (40, 42, "alone")], &[(1, 3, "bb."), (5, 9, "cc."), (9, 12, "zz."), (50, 52, "other")]).unwrap();
        let want = [("bbb.", "bb."), ("ccc.", "cc."), ("zzz.", "zz."), ("alone", ""), ("", "other")];
        assert_eq!(got, want.map(|(a, b)| (a.to_string(), b.to_string())));
    }
    #[test]
    fn refuses_what_never_overlaps() { assert_eq!(lines(&[(1, 2, "a")], &[(5, 6, "a")]), Err("nothing overlaps".into())); }
    #[test]
    fn remembers_answers() {
        let mut e = Letters;
        let mut m = Memory::new(&mut e);
        m.all(&["a".into(), "b".into(), "a".into()]).unwrap();
        m.all(&["b".into()]).unwrap();
        assert_eq!(m.asked, 2);
    }
}
