//! Locate printed equation numbers and their surrounding page regions.
use super::{Line, Page, Side, Window};
use crate::equation::{ANCHOR_EM, WINDOW_EM};

impl Page<'_> {
    // A running title and a printed page number both cross the
    // gutter. Use the body of the page as evidence for short rows of
    // formulas at either margin, unless a full-width passage intervenes.
    pub(super) fn clear_gutter(lines: &[Line]) -> bool {
        let (left, right, bridging) =
            Self::margins(lines.iter().filter(|l| (0.08..0.93).contains(&l.y)));
        left >= 3 && right > 0 && bridging == 0
    }

    pub(super) fn margins<'a>(lines: impl Iterator<Item = &'a Line>) -> (usize, usize, usize) {
        let (mut left, mut right, mut bridging) = (0, 0, 0);
        for l in lines {
            if l.x < 0.35 && l.width > 0.155 && (0.42..=0.50).contains(&l.right()) {
                left += 1;
            }
            if (0.503..0.56).contains(&l.x)
                && l.width > 0.1
                && l.text.chars().filter(|c| c.is_alphabetic()).take(6).count() == 6
            {
                right += 1;
            }
            if l.x < 0.495 && l.right() > 0.505 {
                bridging += 1;
            }
        }
        (left, right, bridging)
    }

    // A paper may switch from two columns to one in its appendix.
    // Match operators and frame the thumbnail in the very same column.
    fn column(&self, label: &Line, em: f64) -> (f64, f64) {
        if label.right() < 0.51 {
            return (0., 0.5);
        }
        if label.right() <= 0.84 {
            return (0., 1.);
        }
        if self.clear_gutter {
            return (0.5, 1.);
        }
        let (left, right, bridging) = Self::margins(
            self.lines
                .iter()
                .filter(|l| (l.y - label.y).abs() < 8. * em),
        );
        let margin = left.max(right);
        let paired = left > 0 && (bridging == 0 || (margin >= 3 && margin > bridging));
        if paired { (0.5, 1.) } else { (0., 1.) }
    }

    pub(super) fn equation_window(
        &self,
        label: &Line,
        height: f64,
        side: Option<Side>,
    ) -> Option<Window> {
        let em = label.size / height;
        if !(0.004..=0.025).contains(&em) {
            return None;
        }
        let (edge, boundary) = self.column(label, em);
        let split = boundary - edge == 0.5;
        // A long expression can end beyond a detached number. Fit the
        // printed overhang, without sampling the neighbouring column.
        let right = self
            .lines
            .iter()
            .filter(|l| {
                (l.y - label.y).abs() < 2. * em
                    && l.x >= edge
                    && l.right() <= boundary
                    && l.right() <= label.right() + 0.03
            })
            .map(Line::right)
            .fold(label.right(), f64::max);
        let end = (right + 0.015).min(boundary);
        let start = self
            .lines
            .iter()
            .filter(|l| (l.y - label.y).abs() < 8. * em)
            .filter(|l| l.x >= edge - 0.005 && l.right() <= end + 0.005)
            .map(|l| l.x)
            .fold(end - (if split { 0.365 } else { 0.57 }), f64::min);
        let start = (start - 0.018).max(edge);
        let (offset, scale) = match side {
            Some(Side::Left) => (0., 0.5),
            Some(Side::Right) => (0.5, 0.5),
            None => (0., 1.),
        };
        Some(Window {
            x: offset + start * scale,
            y: label.y - (ANCHOR_EM - 0.55) * em,
            width: (end - start) * scale,
            height: WINDOW_EM * em,
        })
    }

    pub(super) fn equation(&self, i: usize, height: f64) -> Option<(String, f64)> {
        let line = &self.lines[i];
        if !line.text.ends_with([')', '）'])
            || !((0.425..0.507).contains(&line.right()) || (0.77..0.957).contains(&line.right()))
        {
            return None;
        }
        let label = rx!(r"[（(]\s*(?:[A-Z]\.?)?[1-9][0-9]{0,2}(?:\.[0-9]{1,3})?[a-z]?\s*[）)]$")
            .find(&line.text)?;
        let math = |s: &str| {
            s.contains([
                '=', '≈', '∼', '⇔', '≤', '≥', '≪', '≫', '≡', '∝', '≜', '∑', '∈', '∫', '∥', '→',
                '≔', '+', '−',
            ])
        };
        // Exclude superscripts, order notation and indexed variables.
        // An attached "(n)" can be a separate PDF run even with no
        // visible gap between the function name and its argument.
        let em = line.size / height;
        let prefix = &line.text[..label.start()];
        // PDFKit can put the terminal comma or closing delimiter in the
        // same run as the number. Require a preceding display even then.
        let tail = prefix.ends_with(char::is_whitespace)
            && prefix
                .trim_end()
                .ends_with([',', '.', ')', ']', '}', '，', '。'])
            && prefix.chars().count() <= 6;
        if line.size < self.body * 0.8
            || (!prefix.is_empty()
                && !tail
                && (!math(prefix)
                    || prefix.ends_with(char::is_alphanumeric)
                    || (self.follows_body(line)
                        && prefix.chars().filter(|c| c.is_alphabetic()).count() > 12)))
        {
            return None;
        }
        // A citation followed by punctuation or an index inside a
        // longer expression is not the terminal label of a display.
        if self.lines.iter().any(|run| {
            (run.y - line.y).abs() < 0.55 * em
                && (-3. * em..0.36 * em).contains(&(run.x - line.right()))
                && run.x > line.x
                && run.right() > line.right() + 0.001
        }) || (prefix.is_empty()
            && self.lines.iter().any(|l| {
                (l.y - line.y).abs() < 0.4 * em
                    && (-0.003..0.32 * em).contains(&(line.x - l.right()))
                    && l.x < line.x
            }))
        {
            return None;
        }
        let (scope, boundary) = self.column(line, em);
        if !self.lines.iter().any(|l| {
            l.x >= scope
                && l.x < line.x + 0.002
                && l.right() <= boundary.min(line.right() + 0.03)
                && (-0.031..0.016).contains(&(l.y - line.y))
                && (!tail || (l.y - line.y).abs() < em * 0.6)
                && math(&l.text)
        }) {
            return None;
        }
        // The right-aligned number disambiguates adjacent equations. The
        // closest operator may be in the opposite column or on a subscript.
        let printed_width = (label.as_str().chars().count() as f64 * 0.007).min(line.width);
        Some((label.as_str().to_owned(), line.right() - printed_width / 2.))
    }
}
