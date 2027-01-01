//! Reading and splitting, as pysubs2 and DuoSubs 1.2.0 (Apache 2.0, CK-Explorer) do it.
use regex::Regex;

#[derive(Clone, Debug, Default)]
pub struct Sub { pub start: i64, pub end: i64, pub first: (usize, usize), pub second: (usize, usize), pub a: String, pub b: String }

pub struct File { pub subs: Vec<Sub>, pub tokens: Vec<String> }

/// Languages without spaces between words are also split at spaces. Goes by the letters, as a "Chinese" file can hold both languages.
pub fn open(text: &str) -> File {
    let t = text.trim_start_matches('\u{feff}').replace("\r\n", "\n").replace('\r', "\n");
    // Chinese and Japanese, Sinhala, Thai, Lao and Tibetan, Burmese, Khmer: the same ones as DuoSubs
    let joined = |c: &char| matches!(c, '\u{3040}'..='\u{30ff}' | '\u{3400}'..='\u{9fff}' | '\u{d80}'..='\u{109f}' | '\u{1780}'..='\u{17ff}');
    let n = t.chars().filter(joined).count();
    load(&t, n > t.chars().filter(|c| c.is_alphabetic() && !joined(c)).count())
}

/// The loader's {\i1} back to <i>, as .srt has it. A cue that got half of an italic text gets the missing tag.
pub fn tags(text: &str) -> String {
    let mut t = text.to_string();
    for k in ['i', 'b', 'u', 's'] {
        t = t.replace(&format!("{{\\{k}1}}"), &format!("<{k}>")).replace(&format!("{{\\{k}0}}"), &format!("</{k}>"));
        let (on, off) = (format!("<{k}>"), format!("</{k}>"));
        if t.find(&off).is_some_and(|o| t.find(&on).is_none_or(|i| o < i)) { t.insert_str(0, &on); }
        if t.rfind(&on).is_some_and(|i| t.rfind(&off).is_none_or(|o| o < i)) { t.push_str(&off); }
        t = t.replace(&format!("{on}{off}"), "");
    }
    t
}

fn load(text: &str, spaces: bool) -> File {
    let time = Regex::new(r"(\d{1,2}):(\d{1,2}):(\d{1,2})[.,](\d{1,3})").unwrap();
    let mut events: Vec<(i64, i64, Vec<&str>)> = vec![];
    for line in text.split_inclusive('\n') {
        let t: Vec<i64> = time.captures_iter(line).map(|c| {
            let n = |i: usize| c[i].parse::<i64>().unwrap();
            (n(1) * 3600 + n(2) * 60 + n(3)) * 1000 + n(4) * 10i64.pow(3 - c[4].len() as u32)
        }).collect();
        if t.len() == 2 { events.push((t[0], t[1], vec![])); } else if let Some(e) = events.last_mut() { e.2.push(line); }
    }
    let tags = [(r"< *i *>", r"{\i1}"), (r"< */ *i *>", r"{\i0}"), (r"< *s *>", r"{\s1}"), (r"< */ *s *>", r"{\s0}"), (r"< *u *>", r"{\u1}"),
        (r"< */ *u *>", r"{\u0}"), (r"< *b *>", r"{\b1}"), (r"< */ *b *>", r"{\b0}"), (r"< */? *[a-zA-Z][^>]*>", "")]
        .map(|(a, b)| (Regex::new(a).unwrap(), b));
    let mut events: Vec<(i64, i64, String)> = events.into_iter().map(|(s, e, mut l)| {
        let n = l.len();
        if n >= 2 && l[n - 2].trim().is_empty() && !l[n - 1].trim().is_empty() && l[n - 1].trim().chars().all(|c| c.is_numeric()) { l.truncate(n - 2); }
        let mut x = l.concat().trim().to_string();
        for (r, to) in &tags { x = r.replace_all(&x, regex::NoExpand(to)).into_owned(); }
        (s, e, x.replace('\n', "\\N"))
    }).collect();
    events.sort_by_key(|e| (e.0, e.1));
    let split = Regex::new(if spaces { include_str!("split_space.txt") } else { include_str!("split_plain.txt") }).unwrap();
    let (mut subs, mut tokens) = (vec![], vec![]);
    for (start, end, a) in events {
        let text = a.replace("\\N", "\n");
        let (mut parts, mut at) = (vec![], 0);
        for c in split.captures_iter(&text) {
            let whole = c.get(0).unwrap();
            parts.push(format!("{}{}", &text[at..whole.start()], &c[1]).replace('\n', "\\N").trim().to_string());
            at = whole.end();
        }
        if at < text.len() { parts.push(text[at..].to_string()); }
        let from = tokens.len();
        let mut i = 0;
        while i < parts.len() {
            if parts[i] == "-" && i + 1 < parts.len() { tokens.push(format!("- {}", parts[i + 1])); i += 1; } else { tokens.push(parts[i].clone()); }
            i += 1;
        }
        subs.push(Sub { start, end, first: (from, tokens.len()), a, ..Default::default() });
    }
    File { subs, tokens }
}

#[cfg(test)]
mod tests {
    use super::*;
    const SRT: &str = "\u{feff}2\r\n00:00:03,000 --> 00:00:04,500\r\n<i>Two. Three</i>\r\n\r\n1\r\n00:00:01,000 --> 00:00:02,000\r\n- Hi!\r\n- <font color=\"red\">Oh</font>, you\r\n\r\n";
    #[test]
    fn reads_sorts_and_splits() {
        let f = open(SRT);
        assert_eq!(f.subs.iter().map(|s| (s.start, s.end)).collect::<Vec<_>>(), [(1000, 2000), (3000, 4500)]);
        assert_eq!(f.tokens, [r"- Hi!\N", "- Oh,", "you", r"{\i1}Two.", r"Three{\i0}"]);
    }
    #[test]
    fn languages_without_spaces_are_split_there() {
        let srt = |t: &str| format!("1\n00:00:01,000 --> 00:00:02,000\n{t}\n\n");
        assert_eq!(open(&srt("你好 再見 OK")).tokens, ["你好", "再見", "OK"]);
        assert_eq!(open(&srt("ฉันไม่รู้ ขอบคุณ")).tokens, ["ฉันไม่รู้", "ขอบคุณ"]);
        assert_eq!(open(&srt("Я не знаю")).tokens, ["Я не знаю"]);
        assert_eq!(open(&srt("It is 好 fine")).tokens, ["It is 好 fine"]);
    }
    #[test]
    fn tags_come_back_in_pairs() {
        for (a, b) in [(r"{\i1}One{\i0} two", "<i>One</i> two"), (r"{\i1}Two.", "<i>Two.</i>"), (r"Three{\i0}", "<i>Three</i>"), (r"{\i1}{\i0}", ""),
            (r"end{\i0} {\b1}x", "<i>end</i> <b>x</b>"), (r"a{\i0} b {\i1}c", "<i>a</i> b <i>c</i>"), (r"{\an8}Sign", r"{\an8}Sign")] { assert_eq!(tags(a), b); }
    }
}
