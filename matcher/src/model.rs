//! LaBSE (Apache 2.0) in ONNX Runtime. Gives each text a vector: the same meaning gives about the same vector.
use crate::matching::{dot, Engine, Vector};
use anyhow::{anyhow, Result};
use ort::{environment::Environment, ep, session::Session, value::Tensor};
use std::{path::{Path, PathBuf}, time::{Duration, Instant}};

const SIZE: usize = 768;
const AGAIN: Duration = Duration::from_secs(600); // How long a full card is left alone

/// The word list (1.5 GB) stays in its file, mapped into memory: only the words that are used get read.
/// The card holds only the layers, in 16 bits. A full card means going on with the processor for a while.
pub struct Model {
    s: Session,
    card: bool,
    wanted: bool,
    failed: Instant,
    env: Environment,
    dir: PathBuf,
    list: memmap2::Mmap,
    tokenizer: tokenizers::Tokenizer,
    w: Vec<f32>,
    b: Vec<f32>,
}

fn session(env: &Environment, dir: &Path, card: bool) -> Result<Session> {
    let mut b = Session::builder(env)?.with_intra_threads(std::env::var("THREADS").ok().and_then(|x| x.parse().ok()).unwrap_or(1)).map_err(|e| anyhow!("{e}"))?;
    if card {
        let most = std::env::var("MATCHER_CARD_MB").map_or(Ok(500), |x| x.parse::<usize>())?;
        b = b.with_execution_providers([ep::CUDA::default().with_memory_limit(most << 20)
            .with_arena_extend_strategy(ep::ArenaExtendStrategy::SameAsRequested).build().error_on_failure()]).map_err(|e| anyhow!("{e}"))?;
    }
    Ok(b.commit_from_file(dir.join(if card { "layers-16.onnx" } else { "layers-32.onnx" }))?)
}

fn floats(raw: &[u8]) -> impl Iterator<Item = f32> + '_ { raw.chunks_exact(4).map(|c| f32::from_le_bytes(c.try_into().unwrap())) }

/// Fills up to the next of 6 widths and 4 heights, as newer cards prepare code for every new size (90 ms each).
/// The extra rows repeat the first one.
fn fixed(ids: &[i64], mask: &[i64], n: usize) -> (Vec<i64>, Vec<i64>, usize) {
    let (rows, wide) = (ids.len() / n, [12, 20, 32, 56, 112, 256].into_iter().find(|w| *w >= n).unwrap_or(n));
    let high = [4, 8, 16, 32].into_iter().find(|h| *h >= rows).unwrap_or(rows);
    let fill = |v: &[i64]| (0..high * wide).map(|k| {
        let (r, c) = (k / wide, k % wide);
        let r = if r < rows { r } else { 0 };
        if c < n { v[r * n + c] } else { 0 }
    }).collect();
    (fill(ids), fill(mask), wide)
}

impl Model {
    pub fn open(dir: &Path, wanted: bool) -> Result<Self> {
        let list = unsafe { memmap2::Mmap::map(&std::fs::File::open(dir.join("words.bin"))?)? };
        let raw = std::fs::read(dir.join("dense.safetensors"))?;
        let t = safetensors::SafeTensors::deserialize(&raw)?;
        let (w, b) = (floats(t.tensor("linear.weight")?.data()).collect(), floats(t.tensor("linear.bias")?.data()).collect());
        let tokenizer = tokenizers::from_file(dir.join("tokenizer.json")).map_err(|e| anyhow!("{e}"))?;
        let env = ort::init().with_name("matcher").build()?; // Only one is allowed
        let first = if wanted { session(&env, dir, true) } else { Err(anyhow!("turned off")) };
        let (s, card) = match first {
            Ok(s) => (s, true),
            Err(e) => {
                eprintln!("Without the card: {e}");
                (session(&env, dir, false)?, false)
            }
        };
        Ok(Model { s, card, wanted, failed: Instant::now(), env, dir: dir.into(), list, tokenizer, w, b })
    }

    pub fn on_card(&self) -> bool { self.card }

    /// Before each job: tries the card again once it has been left alone for long enough.
    pub fn again(&mut self) {
        if self.wanted && !self.card && self.failed.elapsed() > AGAIN {
            self.failed = Instant::now();
            match session(&self.env, &self.dir, true) {
                Ok(s) => (self.s, self.card) = (s, true),
                Err(e) => eprintln!("Still without the card: {e}"),
            }
        }
    }

    /// (ids, mask, width), filled up with zeros. At most 256 tokens, as the model's settings say.
    fn ids(&self, texts: &[String]) -> Result<(Vec<i64>, Vec<i64>, usize)> {
        let mut all = vec![];
        for t in texts {
            let e = self.tokenizer.encode(t.as_str(), &Default::default()).wait().map_err(|e| anyhow!("{e}"))?;
            let mut v: Vec<i64> = e[0].ids().iter().map(|&x| x as i64).collect();
            if v.len() > 256 {
                let end = *v.last().unwrap();
                v.truncate(255);
                v.push(end);
            }
            all.push(v);
        }
        let n = all.iter().map(Vec::len).max().unwrap_or(0);
        let (mut ids, mut mask) = (vec![], vec![]);
        for v in all {
            mask.extend((0..n).map(|i| (i < v.len()) as i64));
            ids.extend(v.iter().copied().chain(std::iter::repeat(0)).take(n));
        }
        Ok((ids, mask, n))
    }

    fn ask(&mut self, ids: &[i64], mask: &[i64], n: usize) -> Result<Vec<Vector>> {
        let shape = [ids.len() / n, n];
        let mut words = Vec::with_capacity(ids.len() * SIZE);
        for &i in ids {
            let p = i as usize * SIZE * 4;
            words.extend(floats(&self.list[p..p + SIZE * 4]));
        }
        let out = self.s.run(ort::inputs![
            "words" => Tensor::from_array(([shape[0], n, SIZE], words))?,
            "input_ids" => Tensor::from_array((shape, ids.to_vec()))?,
            "attention_mask" => Tensor::from_array((shape, mask.to_vec()))?,
            "token_type_ids" => Tensor::from_array((shape, vec![0i64; ids.len()]))?
        ])?;
        let (_, x) = out[0].try_extract_tensor::<f32>()?;
        Ok(x.chunks_exact(SIZE).map(|x| {
            // The last layer: 768 x 768, tanh, then length 1
            let mut y: Vector = self.w.chunks_exact(SIZE).zip(&self.b).map(|(r, b)| (dot(r, x) + b).tanh()).collect();
            let n = dot(&y, &y).sqrt().max(1e-12);
            y.iter_mut().for_each(|v| *v /= n);
            y
        }).collect())
    }
}

impl Engine for Model {
    fn embed(&mut self, texts: &[String]) -> Result<Vec<Vector>> {
        let (ids, mask, n) = self.ids(texts)?;
        let most = match n { 0..=56 => 32, 57..=112 => 16, _ => 8 }; // Keeps the card's memory use small
        if texts.len() > most {
            let (a, b) = texts.split_at(most);
            let mut v = self.embed(a)?;
            v.extend(self.embed(b)?);
            return Ok(v);
        }
        if self.card {
            let (ids, mask, n) = fixed(&ids, &mask, n);
            match self.ask(&ids, &mask, n) {
                Ok(mut v) => {
                    v.truncate(texts.len());
                    return Ok(v);
                }
                Err(e) => {
                    eprintln!("The card stopped, so the processor goes on: {e}");
                    self.s = session(&self.env, &self.dir, false)?;
                    (self.card, self.failed) = (false, Instant::now());
                }
            }
        }
        self.ask(&ids, &mask, n)
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn sizes_are_filled_up() {
        let (ids, mask, n) = super::fixed(&[1, 2, 3, 4, 5, 0], &[1, 1, 1, 1, 1, 0], 3);
        assert_eq!((ids.len(), mask.len(), n), (48, 48, 12));
        assert_eq!((&ids[..4], &ids[12..16], &ids[24..28]), (&[1, 2, 3, 0][..], &[4, 5, 0, 0][..], &[1, 2, 3, 0][..]));
        assert_eq!(mask.iter().sum::<i64>(), 3 + 2 + 3 + 3);
    }
}
