//! Find the printed extent of a numbered display in a local
//! window. This only frames an optional thumbnail. Selection, navigation
//! and rendering of the page use the publisher's original coordinates.
use crate::error::{Result, fail};
use serde::Serialize;

// A derivation can have several aligned rows with only the last
// numbered. Spend more of the fixed raster budget above the anchor.
pub(crate) const WINDOW_EM: f64 = 20.;
pub(crate) const ANCHOR_EM: f64 = 14.;

#[derive(Serialize)]
pub struct Excerpt {
    crop: Option<Crop>,
}

#[derive(Serialize)]
struct Crop {
    x: usize,
    y: usize,
    width: usize,
    height: usize,
}

struct Band {
    top: usize,
    end: usize,
    left: usize,
    right: usize,
    content_top: Option<usize>,
}

impl Band {
    // A preceding alignment row may contain the entire left operand
    // and a fraction. It need not be centered. A printed equation
    // number of its own, or a line of body type, should stop the scan.
    fn stacked(&self, gap: usize, width: usize, em: f64, continued: bool) -> bool {
        let tall = (self.end - self.top) as f64 / em;
        gap as f64 <= em * 0.55
            && self.right * 100 < 94 * width
            && (self.right - self.left) * 4 > width
            && (tall >= 1.55
                || (tall >= 1.1
                    && (self.left * 12 > width || (continued && self.right * 4 < width * 3))))
    }

    fn adjacent(&self, gap: usize, width: usize, em: f64) -> bool {
        let gap = gap as f64 / em;
        let left = self.left as f64 / width as f64;
        let right = self.right as f64 / width as f64;
        let short = ((self.end - self.top) as f64) < em * 0.8;
        // A continuation line is generally taller and further from
        // the main row than a script. Require indents on both sides
        // and keep successive numbered displays separate.
        let inset = left > 0.085 && right < 0.86;
        if inset && (self.end - self.top) as f64 >= 1.3 * em {
            // Stacked limits or fractions on a preceding unnumbered row.
            return gap <= 0.56;
        }
        if inset && (0.15..0.46).contains(&(right - left)) {
            return gap <= 0.68;
        }
        if left < 0.085 && (right - left > 0.38 || right < 0.38) {
            return gap <= 0.06 && short;
        }
        (gap <= 0.54 && inset && (right - left < 0.46 || short))
            || (gap < 0.27 && right < 0.91)
            || (gap < 0.17 && short)
    }
}

pub fn crop(width: usize, height: usize, rgba: &[u8]) -> Result<Excerpt> {
    if !(32..=2048).contains(&width)
        || !(24..=1024).contains(&height)
        || rgba.len() != width * height * 4
    {
        return Err(fail("INVALID_ARGUMENT"));
    }
    let em = height as f64 / WINDOW_EM;
    // At small raster sizes the antialiased fringes of two distinct
    // baselines can touch. Use their solid strokes for separation.
    let threshold = if em < 12. { 720 } else { 840 };
    let mut bands: Vec<Band> = Vec::new();
    for (y, row) in rgba.chunks_exact(width * 4).enumerate() {
        // Alpha has already been composited onto opaque white.
        let mut ink =
            row.as_chunks::<4>().0.iter().enumerate().filter(|(_, p)| {
                u16::from(p[0]) + 2 * u16::from(p[1]) + u16::from(p[2]) < threshold
            });
        let Some((left, _)) = ink.next() else {
            continue;
        };
        let right = ink.next_back().map_or(left + 1, |(x, _)| x + 1);
        let content_top = (left * 4 <= width * 3).then_some(y);
        if let Some(b) = bands.last_mut().filter(|b| b.end == y) {
            b.end += 1;
            b.content_top = b.content_top.or(content_top);
            b.left = b.left.min(left);
            b.right = b.right.max(right);
        } else {
            bands.push(Band {
                top: y,
                end: y + 1,
                left,
                right,
                content_top,
            });
        }
    }
    Ok(Excerpt {
        crop: bounds(&bands, width, height, em),
    })
}

fn bounds(bands: &[Band], width: usize, height: usize, em: f64) -> Option<Crop> {
    let mid = (ANCHOR_EM * em).round() as usize;
    let (label, number) = bands
        .iter()
        .enumerate()
        .filter(|(_, b)| b.right * 5 > width * 4 && (b.end - b.top) as f64 > em * 0.35)
        .min_by_key(|(_, b)| b.top.saturating_sub(mid) + mid.saturating_sub(b.end))?;
    if (number.top.saturating_sub(mid) + mid.saturating_sub(number.end)) as f64 > em * 0.64 {
        return None;
    }
    let mut first = label;

    // A long display may force the number onto its own line below
    // the denominator. Include the main expression above its limits.
    // Some publishers place the number so low that its last strokes
    // overlap the next paragraph. If its first half is isolated on the
    // right and the wide ink starts below the equation, end the preview
    // above that number. Its title remains the navigation label.
    let overlap = number.content_top.is_some_and(|top| {
        (top - number.top) as f64 >= em * 0.42
            && number.end as f64 > mid as f64 + em
            && number.left * 10 < width
    });
    let mut detached = number.content_top.is_none() || overlap;
    while first > 0 {
        let prev = &bands[first - 1];
        let gap = bands[first].top - prev.end;
        // The short final word of the preceding paragraph can fall
        // level with the upper limit of a sum in another part of the row.
        if !detached
            && prev.left * 12 < width
            && prev.right + (em.ceil() as usize) < bands[first].left
        {
            break;
        }
        if !(prev.adjacent(gap, width, em)
            || prev.stacked(
                gap,
                width,
                em,
                (number.end - bands[first].top) as f64 > 3. * em,
            )
            || (detached && gap as f64 <= em * 0.65))
        {
            break;
        }
        detached &= prev.right * 100 < width * 87 && ((prev.end - prev.top) as f64) < em;
        first -= 1;
    }
    let mut last = label.checked_sub(usize::from(overlap))?;
    if first > last {
        return None;
    }
    while !overlap && let Some(next) = bands.get(last + 1) {
        let gap = next.top - bands[last].end;
        // A superscript facing another fraction across the baseline
        // gap belongs to the closer row, not to the current equation.
        if (gap as f64 > 0.33 * em
            && ((next.end - next.top) as f64) < em * 0.6
            && bands
                .get(last + 2)
                .is_some_and(|b| (b.top - next.end) * 3 < gap))
            || !next.adjacent(gap, width, em)
        {
            break;
        }
        last += 1;
    }
    let lines = &bands[first..=last];
    let left = lines.iter().map(|b| b.left).min()?;
    let right = lines.iter().map(|b| b.right).max()?;
    let top = bands[first].top;
    let end = bands[last].end;
    // No reliable preview at the window edge, or if only the label
    // could be located. The original destination remains usable.
    if top == 0 || end == height || left == 0 || right == width || left * 4 > width * 3 {
        return None;
    }
    let before = if first == 0 { 0 } else { bands[first - 1].end };
    let after = bands.get(last + 1).map_or(height, |b| b.top);
    let pad = (em * 0.45).ceil() as usize;
    let x = left.saturating_sub(pad);
    let y = top - pad.min((top - before) / 2);
    Some(Crop {
        x,
        y,
        width: (right + pad).min(width) - x,
        height: end + pad.min((after - end) / 2) - y,
    })
}
