//! Printed headings when the document has no embedded outline.
//! Use the paragraph and column geometry around a potential title.
use super::{Line, Page};

impl Page<'_> {
    // A section in a printed table of contents shares its baseline
    // with a page number. Decimal columns and running text do not
    // normally have a second right-aligned integer on a different row.
    fn listed(&self, start: &Line, end: usize) -> bool {
        self.lines[end..].iter().take(3).any(|number| {
            (start.y - number.y).abs() < 0.005
                && number.x > start.right()
                && number.text.len() <= 4
                && number.text.bytes().all(|b| b.is_ascii_digit())
                && self.lines.iter().any(|other| {
                    (number.right() - other.right()).abs() < 0.006
                        && (number.y - other.y).abs() > 0.012
                        && other.text.len() <= 4
                        && other.text.bytes().all(|b| b.is_ascii_digit())
                })
        })
    }

    // A larger, unnumbered heading needs an actual paragraph below it,
    // aligned at the left margin or centered in the same column. Infer
    // the hierarchy from that paragraph, not from a vocabulary of topics.
    fn unnumbered(&self, i: usize, end: usize, title: &str) -> Option<usize> {
        let start = &self.lines[i];
        if start.size < self.body * 1.06
            || !(start.bold || (!start.font.is_empty() && start.font != self.font))
            || !title
                .starts_with(|c: char| c.is_uppercase() || matches!(c, '\u{3400}'..='\u{9fff}'))
            || title.chars().filter(|c| c.is_alphabetic()).take(5).count() < 5
            || title.contains([':', '：', '=', '∈', '…', '。', ';', '；'])
            || self.follows_body(start)
        {
            return None;
        }
        let right = self.lines[end - 1].right();
        let center = (start.x + right) * 0.5;
        // A mathematical expression or a change of font splits a line
        // into runs in PDF.js. Measure its physical width, not the width
        // of the first run. Never include text past the next gutter.
        let lines = &self.lines[end..];
        for (i, body) in lines.iter().take(12).enumerate() {
            if !(0.012..0.053).contains(&(body.y - start.y))
                || !(1.06..1.30).contains(&(start.size / body.size))
                || body.x > start.x + 0.015
            {
                continue;
            }
            let mut edge = body.right();
            let mut letters = body.text.chars().filter(|c| c.is_alphabetic()).count();
            for run in lines[i + 1..].iter().take(32) {
                if (run.y - body.y).abs() > 0.007 || !(-0.015..0.028).contains(&(run.x - edge)) {
                    break;
                }
                edge = edge.max(run.right());
                letters += run.text.chars().filter(|c| c.is_alphabetic()).count();
            }
            let left = (start.x - body.x).abs() < 0.015;
            if edge - body.x >= 0.21
                && letters >= 12
                && edge + 0.014 > right
                && (left || (center - (edge + body.x) * 0.5).abs() < 0.018)
                && lines[i + 1..].iter().take(36).any(|other| {
                    (0.008..0.025).contains(&(other.y - body.y))
                        && (other.x - body.x).abs() < 0.017
                        && (other.size / body.size - 1.).abs() < 0.08
                })
            {
                return Some(usize::from(start.size < body.size * 1.14 && left));
            }
        }
        None
    }

    /// Ignore prose fragments and table cells. Check only the space
    /// outside this run group; touching indices *inside* a title are valid.
    fn isolated(&self, i: usize, end: usize) -> bool {
        let first = &self.lines[i];
        let right = self.lines[end - 1].right();
        if let Some(previous) = self.lines[..i].last()
            && (previous.y - first.y).abs() < 0.005
            && previous.x < first.x + 0.001
        {
            let gap = first.x - previous.right();
            if (-0.012..0.023).contains(&gap)
                || (gap.abs() < 0.09 && previous.text.len() == 1 && first.text.len() == 1)
            {
                return false;
            }
        }
        let mut rest = self.lines[end..]
            .iter()
            .take_while(|run| (run.y - first.y).abs() < 0.005);
        let Some(next) = rest.next() else { return true };
        // A compact grid of separate cells often begins with "Method".
        !(0.0..0.024).contains(&(next.x - right))
            && !(next.x > right && next.x - right < 0.09 && rest.next().is_some())
    }

    fn numbered(&self, i: usize, end: usize, label: &str, rest: &str, tier: usize) -> bool {
        let start = &self.lines[i];
        if !rest.starts_with(|c: char| c.is_alphabetic() || matches!(c, '“' | '"' | '('))
            || rest.starts_with(char::is_lowercase) && !label.contains('.')
            || rest.chars().filter(|c| c.is_alphabetic()).take(2).count() < 2
        {
            return false;
        }
        // Lists retain body type and often begin with a bold phrase.
        // A wrapped heading continues in its own font and size.
        if tier == 0 && label.ends_with('.') {
            let body_follows = self.lines[end..].iter().take(6).any(|line| {
                (0.006..0.024).contains(&(line.y - start.y))
                    && (-0.01..0.065).contains(&(line.x - start.x))
                    && line.size * 1.055 >= start.size
                    && (line.font != start.font
                        || !line.bold && start.bold
                        || line.y - start.y < 0.0165
                        || !line.bold && line.font == self.font)
            });
            if body_follows
                || (start.size < self.body * 1.055
                    && label.len() == 2
                    && label.as_bytes()[0].is_ascii_uppercase()
                    && rest.ends_with('?'))
            {
                return false;
            }
        }
        let separate = end > i + 1 && label == start.text;
        if end > i + 1
            && !separate
            && start.text.len() < label.len()
            && start.font != self.lines[i + 1].font
        {
            return false;
        }
        if separate
            && end > i + 2
            && self.lines[i + 1].text.len() == 1
            && self.lines[i + 2].x - self.lines[i + 1].right() > 0.012
        {
            return false;
        }
        if start.bold {
            return true;
        }
        if rest.starts_with('(') || self.follows_body(start) {
            return false;
        }
        if !separate || (tier > 0 && end > i + 2 && self.lines[end - 1].font == start.font) {
            return true;
        }
        let run = &self.lines[i + 1];
        // Standalone variables, footnotes and checkboxes often use a
        // different face from the text that follows them.
        let cjk = rest.contains(|c: char| matches!(c, '\u{3400}'..='\u{9fff}'));
        let capitals =
            rest.chars().any(|c| c.is_uppercase()) && !rest.chars().any(|c| c.is_lowercase());
        (capitals || (start.size - run.size).abs() <= 0.55)
            && (start.font == run.font || cjk)
            && run.x - start.right() >= 0.008
    }

    // PDFKit may report a single substitute face for the entire
    // page. A hierarchical number alone can also be a decimal.
    // Require a distinct break and an aligned paragraph immediately
    // below it, not another cell in the same grid.
    fn paragraph_below(&self, start: &Line) -> bool {
        self.lines.iter().enumerate().any(|(i, run)| {
            if !(0.0195..0.043).contains(&(run.y - start.y))
                || (run.x - start.x).abs() >= 0.013
                || !(0.89..1.11).contains(&(run.size / self.body))
            {
                return false;
            }
            let (text, end) = self.line(i);
            self.lines[end - 1].right() - start.x > 0.19
                && text.chars().filter(|c| c.is_alphabetic()).take(10).count() == 10
        })
    }

    // A joined single letter is ambiguous ("A Comparison ...").
    // Accept it only with matching printed siblings or a child.
    fn appendix(&self, start: &Line, label: &str, rest: &str) -> bool {
        if label.len() != 1
            || !label.as_bytes()[0].is_ascii_uppercase()
            || start.size <= self.body * 1.06
            || !rest.starts_with(char::is_uppercase)
        {
            return false;
        }
        let letter = label.as_bytes()[0];
        self.lines.iter().any(|other| {
            let prefix = other.text.split(' ').next().unwrap_or_default();
            let Some(&first) = prefix.as_bytes().first() else {
                return false;
            };
            if first == letter && level(prefix, false).is_some_and(|n| n > 0) {
                return true;
            }
            prefix.len() == 1
                && first.is_ascii_uppercase()
                && first.abs_diff(letter) == 1
                && (other.size - start.size).abs() < 0.35
                && other
                    .text
                    .get(2..)
                    .is_some_and(|tail| tail.starts_with(char::is_uppercase))
        })
    }

    pub(super) fn section(&self, i: usize) -> Option<(String, usize, usize)> {
        let start = &self.lines[i];
        if self.body == 0. || !(0.92..=1.7).contains(&(start.size / self.body)) {
            return None;
        }
        let distinct = start.bold
            || start.size > self.body * 1.065
            || (!self.font.is_empty() && !start.font.is_empty() && start.font != self.font);
        if !distinct {
            let prefix = start.text.split(' ').next()?;
            if level(prefix, false).is_none_or(|depth| depth == 0)
                || self.follows_body(start)
                || !self.paragraph_below(start)
            {
                return None;
            }
        }
        let (mut title, mut next) = self.line(i);
        if title.chars().count() > 160
            || title.chars().filter(|c| c.is_alphabetic()).take(2).count() < 2
            || title.ends_with(['.', '。', ':', '：', ';', '；', ',', '，'])
        {
            return None;
        }
        if title.contains(". . .") || title.contains("......") || title.contains("………") {
            return None;
        }
        let tier = if familiar(&title)
            || rx!(r"^(第[一二三四五六七八九十百0-9]{1,4}[章节]|[一二三四五六七八九十]{1,3}、)")
                .is_match(&title)
        {
            0
        } else if let Some((label, rest)) = title.split_once(' ')
            && let Some(level) = level(label, next > i + 1 && label == start.text)
                .or_else(|| self.appendix(start, label, rest).then_some(0))
        {
            if (!distinct && rest.starts_with(char::is_lowercase))
                || !self.numbered(i, next, label, rest, level)
            {
                return None;
            }
            level
        } else {
            self.unnumbered(i, next, &title)?
        };
        if self.listed(start, next) || !self.isolated(i, next) {
            return None;
        }
        // Wrapped headings use the title's indentation, not its label's.
        let title_run = &self.lines[if next > i + 1 && level(&start.text, true).is_some() {
            i + 1
        } else {
            i
        }];
        if let Some(tail) = self.lines.get(next)
            && self.lines[next - 1].right() - title_run.x > 0.25
            && ((tail.bold && title_run.bold)
                || (!tail.font.is_empty() && tail.font == title_run.font && tail.font != self.font))
            && (tail.size - title_run.size).abs() < 0.35
            && ((tail.x - title_run.x).abs() < 0.008
                || (title_run
                    .text
                    .split_once(' ')
                    .is_some_and(|(prefix, _)| level(prefix, false).is_some())
                    && (0.012..0.055).contains(&(tail.x - title_run.x))))
            && (0.009..=0.024).contains(&(tail.y - title_run.y))
            && tail.text.starts_with(char::is_alphabetic)
            && !tail.text.contains([':', '：'])
            && !familiar(&tail.text)
            && title.chars().count() + tail.text.chars().count() < 160
        {
            title.push(' ');
            title.push_str(&tail.text);
            next += 1;
        }
        Some((title, tier, next))
    }
}

pub(super) fn level(token: &str, separate: bool) -> Option<usize> {
    let label = token.strip_suffix('.').unwrap_or(token);
    if token.ends_with('.') && rx!(r"^(?:I{1,3}|IV|VI{0,3}|IX|X)$").is_match(label) {
        return Some(0);
    }
    let parts = label.split('.').count();
    if parts > 4 {
        return None;
    }
    for (n, s) in label.split('.').enumerate() {
        if n == 0
            && s.len() == 1
            && s.as_bytes()[0].is_ascii_uppercase()
            && (separate || token.ends_with('.') || parts > 1)
        {
            continue;
        }
        if !(1..=2).contains(&s.len())
            || s.starts_with('0')
            || !s.bytes().all(|x| x.is_ascii_digit())
        {
            return None;
        }
    }
    Some(parts - 1)
}

fn familiar(title: &str) -> bool {
    matches!(
        title.to_ascii_lowercase().as_str(),
        "abstract"
            | "summary"
            | "introduction"
            | "related work"
            | "background"
            | "method"
            | "methods"
            | "experiments"
            | "results"
            | "discussion"
            | "conclusion"
            | "conclusions"
            | "limitations"
            | "acknowledgements"
            | "acknowledgments"
            | "ethics statement"
            | "impact statement"
            | "references"
            | "bibliography"
            | "appendix"
            | "supplementary material"
            | "摘要"
            | "引言"
            | "相关工作"
            | "方法"
            | "实验"
            | "实验结果"
            | "讨论"
            | "结论"
            | "局限性"
            | "参考文献"
            | "致谢"
            | "附录"
    )
}
