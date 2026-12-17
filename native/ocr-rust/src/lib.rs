use image::{imageops, RgbImage};
#[cfg(target_os = "macos")]
use pyo3::{buffer::PyBuffer, types::PyBytes};
#[cfg(not(target_os = "macos"))]
use std::{path::Path, sync::OnceLock};
#[cfg(not(target_os = "macos"))]
use ort::{
    environment::Environment,
    ep,
    session::{
        builder::{AutoDevicePolicy, GraphOptimizationLevel},
        Session,
    },
    value::Tensor,
};
use pyo3::{
    exceptions::{PyRuntimeError, PyValueError},
    prelude::*,
};
use regex::Regex;
use std::{
    borrow::Cow,
    sync::{LazyLock, Mutex},
};

type Failure = Box<dyn std::error::Error + Send + Sync>;
type Value = (u64, u16);
type LineResult = (Option<(u64, f64)>, f64, String, Vec<String>);
const MODEL_HEIGHT: usize = 48;
#[cfg(target_os = "macos")]
type Session = Py<PyAny>;
#[cfg(not(target_os = "macos"))]
static ENVIRONMENT: OnceLock<Result<Environment, String>> = OnceLock::new();

struct Model {
    session: Session,
    alphabet: Vec<String>,
}

static NORM_LUT: LazyLock<[f32; 256]> =
    LazyLock::new(|| std::array::from_fn(|v| (f32::from(v as u8) / 255.0 - 0.5) / 0.5));

impl Model {
    #[cfg(not(target_os = "macos"))]
    fn load(environment: &Environment, path: &Path, intra_threads: usize) -> Result<Self, Failure> {
        let session = Session::builder(environment)?
            .with_auto_device(AutoDevicePolicy::PreferCPU)
            .map_err(|error| error.to_string())?
            .with_execution_providers([ep::CPU::default().with_arena_allocator(false).build()])
            .map_err(|error| error.to_string())?
            .with_optimization_level(GraphOptimizationLevel::All)
            .map_err(|error| error.to_string())?
            .with_memory_pattern(false)
            .map_err(|error| error.to_string())?
            .with_intra_threads(intra_threads)
            .map_err(|error| error.to_string())?
            .with_inter_threads(1)
            .map_err(|error| error.to_string())?
            .with_intra_op_spinning(false)
            .map_err(|error| error.to_string())?
            .commit_from_file(path)?;
        let dictionary = session
            .metadata()?
            .custom("character")
            .ok_or("missing model alphabet")?;
        Ok(Self::from_dictionary((session, dictionary)))
    }

    fn from_dictionary((session, dictionary): (Session, String)) -> Self {
        let alphabet = std::iter::once(String::new())
            .chain(dictionary.lines().map(str::to_owned))
            .chain(std::iter::once(" ".into()))
            .collect();
        Self { session, alphabet }
    }

    fn read(&mut self, image: &RgbImage, minimum_width: usize) -> Result<(String, f64), Failure> {
        let ratio_width =
            MODEL_HEIGHT as f64 * f64::from(image.width()) / f64::from(image.height());
        let width = (ratio_width.ceil() as usize)
            .max(minimum_width)
            .next_multiple_of(4);
        let resized_width = ratio_width.ceil() as usize;
        if width > 8192 {
            return Err("OCR input is too wide".into());
        }
        // RapidOCR uses cv2.INTER_LINEAR, which samples four neighbors even
        // when shrinking. imageops::Triangle antialiases over a larger area
        // and erases the thin classic HUD strokes before inference.
        // Fuse linear resize + NORM_LUT planar transpose into one pass with no intermediate image.
        let input = resize_linear_to_nchw(image, resized_width, width, MODEL_HEIGHT);
        self.infer(input, width)
    }

    #[cfg(target_os = "macos")]
    fn infer(&self, input: Vec<f32>, width: usize) -> Result<(String, f64), Failure> {
        // Python and Rust share Python's ORT runtime on macOS. Copy only the small
        // normalized input. Decode the large output in place under its buffer lease.
        Python::attach(|py| -> Result<_, Failure> {
            let data = PyBytes::new(py, bytemuck::cast_slice(&input));
            let output = self.session.bind(py).call1((data, MODEL_HEIGHT, width))?;
            let buffer = PyBuffer::<f32>::get(&output)?;
            let shape = buffer.shape();
            if shape.len() != 3 || shape[0] != 1 || shape[2] != self.alphabet.len() {
                return Err("unexpected OCR output dimensions".into());
            }
            let view = buffer.as_slice(py).ok_or("non-contiguous OCR output")?;
            Ok(decode(view, &self.alphabet, |v| v.get()))
        })
    }

    #[cfg(not(target_os = "macos"))]
    fn infer(&mut self, input: Vec<f32>, width: usize) -> Result<(String, f64), Failure> {
        let tensor = Tensor::from_array(([1, 3, MODEL_HEIGHT, width], input.into_boxed_slice()))?;
        let output = self.session.run(ort::inputs![tensor])?;
        let (shape, probabilities) = output[0].try_extract_tensor::<f32>()?;
        if shape.len() != 3 || shape[0] != 1 || shape[2] != self.alphabet.len() as i64 {
            return Err("unexpected OCR output dimensions".into());
        }
        Ok(decode(probabilities, &self.alphabet, |v| *v))
    }
}

fn linear_coordinate(index: u32, source: u32, target: u32) -> (usize, usize, i64) {
    let position = (f64::from(index) + 0.5) * f64::from(source) / f64::from(target) - 0.5;
    let left = position.floor();
    let fraction = ((position - left) * 2048.0).round_ties_even() as i64;
    (
        left.max(0.0).min(f64::from(source - 1)) as usize,
        (left + 1.0).max(0.0).min(f64::from(source - 1)) as usize,
        fraction,
    )
}

fn resize_linear_to_nchw(
    image: &RgbImage,
    resized_width: usize,
    padded_width: usize,
    height: usize,
) -> Vec<f32> {
    let src_w = image.width();
    let src_h = image.height();
    let src_stride = src_w as usize * 3;
    let src = image.as_raw();
    let x_lut: Vec<(usize, usize, i64, i64)> = (0..resized_width as u32)
        .map(|x| {
            let (x0, x1, fx) = linear_coordinate(x, src_w, resized_width as u32);
            (x0 * 3, x1 * 3, fx, 2048 - fx)
        })
        .collect();
    let y_lut: Vec<(usize, usize, i64, i64)> = (0..height as u32)
        .map(|y| {
            let (y0, y1, fy) = linear_coordinate(y, src_h, height as u32);
            (y0 * src_stride, y1 * src_stride, fy, 2048 - fy)
        })
        .collect();
    let plane = height * padded_width;
    let norm = &*NORM_LUT;
    let mut input = vec![0.0_f32; 3 * plane];
    let (r_plane, gb_plane) = input.split_at_mut(plane);
    let (g_plane, b_plane) = gb_plane.split_at_mut(plane);
    for (y, &(y0_off, y1_off, fy, fy_inv)) in y_lut.iter().enumerate() {
        let row0 = &src[y0_off..y0_off + src_stride];
        let row1 = &src[y1_off..y1_off + src_stride];
        let dst_row = y * padded_width;
        let r_dst = &mut r_plane[dst_row..dst_row + resized_width];
        let g_dst = &mut g_plane[dst_row..dst_row + resized_width];
        let b_dst = &mut b_plane[dst_row..dst_row + resized_width];
        for (x, &(x0_off, x1_off, fx, fx_inv)) in x_lut.iter().enumerate() {
            let r0 = i64::from(row0[x0_off]) * fx_inv + i64::from(row0[x1_off]) * fx;
            let r1 = i64::from(row1[x0_off]) * fx_inv + i64::from(row1[x1_off]) * fx;
            let r = ((r0 * fy_inv + r1 * fy + (1 << 21)) >> 22) as u8;
            let g0 = i64::from(row0[x0_off + 1]) * fx_inv + i64::from(row0[x1_off + 1]) * fx;
            let g1 = i64::from(row1[x0_off + 1]) * fx_inv + i64::from(row1[x1_off + 1]) * fx;
            let g = ((g0 * fy_inv + g1 * fy + (1 << 21)) >> 22) as u8;
            let b0 = i64::from(row0[x0_off + 2]) * fx_inv + i64::from(row0[x1_off + 2]) * fx;
            let b1 = i64::from(row1[x0_off + 2]) * fx_inv + i64::from(row1[x1_off + 2]) * fx;
            let b = ((b0 * fy_inv + b1 * fy + (1 << 21)) >> 22) as u8;
            // Callers pass RGB arrays to both NativeOcr and RapidOCR.
            r_dst[x] = norm[usize::from(r)];
            g_dst[x] = norm[usize::from(g)];
            b_dst[x] = norm[usize::from(b)];
        }
    }
    input
}

#[cfg(test)]
fn resize_linear(image: &RgbImage, width: u32, height: u32) -> RgbImage {
    let src_w = image.width();
    let src_h = image.height();
    let src_stride = src_w as usize * 3;
    let src = image.as_raw();
    let x_lut: Vec<(usize, usize, i64)> = (0..width)
        .map(|x| {
            let (x0, x1, fx) = linear_coordinate(x, src_w, width);
            (x0 * 3, x1 * 3, fx)
        })
        .collect();
    let y_lut: Vec<(usize, usize, i64)> = (0..height)
        .map(|y| {
            let (y0, y1, fy) = linear_coordinate(y, src_h, height);
            (y0 * src_stride, y1 * src_stride, fy)
        })
        .collect();
    let mut out = Vec::with_capacity(width as usize * height as usize * 3);
    for &(y0_off, y1_off, fy) in &y_lut {
        let row0 = &src[y0_off..y0_off + src_stride];
        let row1 = &src[y1_off..y1_off + src_stride];
        let fy_inv = 2048 - fy;
        for &(x0_off, x1_off, fx) in &x_lut {
            let fx_inv = 2048 - fx;
            for c in 0..3 {
                let top = i64::from(row0[x0_off + c]) * fx_inv + i64::from(row0[x1_off + c]) * fx;
                let bottom =
                    i64::from(row1[x0_off + c]) * fx_inv + i64::from(row1[x1_off + c]) * fx;
                out.push(((top * fy_inv + bottom * fy + (1 << 21)) >> 22) as u8);
            }
        }
    }
    RgbImage::from_raw(width, height, out).unwrap()
}

fn decode<T>(probabilities: &[T], alphabet: &[String], value: impl Fn(&T) -> f32) -> (String, f64) {
    let mut previous = 0;
    let mut sum = 0.0;
    let mut count = 0;
    let mut text = String::new();
    for step in probabilities.chunks_exact(alphabet.len()) {
        let mut best = 0;
        let mut best_score = value(&step[0]);
        for (index, item) in step.iter().enumerate().skip(1) {
            let score = value(item);
            if score > best_score {
                best = index;
                best_score = score;
            }
        }
        if best != previous && best != 0 {
            text.push_str(&alphabet[best]);
            sum += (f64::from(best_score) * 100_000.0).round() / 100_000.0;
            count += 1;
        }
        previous = best;
    }
    let confidence = if count == 0 {
        0.0
    } else {
        (sum * 100_000.0 / f64::from(count)).round() / 100_000.0
    };
    (text, confidence)
}

static EXP: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)^\s*(?:(EXP[.:]?)\s*)?((?:[0-9]{1,3}(?:,[0-9]{3})+)|[0-9]{1,12})\s*([\[({])\s*([0-9]{1,2})[.,]([0-9]{2})\s*([%％xX×]?)\s*([\])}]{0,3})\s*$").unwrap()
});
static LABEL: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?i)^EXP[.:]?\s*[0-9]").unwrap());

fn parse(raw: &str) -> Option<Value> {
    let fields = EXP.captures(raw)?;
    let percent = &fields[6];
    if fields[7].is_empty() && (fields.get(1).is_none() || !matches!(percent, "%" | "％")) {
        return None;
    }
    let digits = fields[2].replace(',', "");
    if digits.len() > 12 {
        return None;
    }
    let exp = digits.parse().ok()?;
    let integer = fields[4].parse::<u16>().ok()?;
    let decimal = fields[5].parse::<u16>().ok()?;
    Some((exp, integer * 100 + decimal))
}

static RECOVER_EXP: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)^\s*(?:EXP[.:]?\s*)?((?:[0-9]{1,3}(?:,[0-9]{3})+)|[0-9]{1,12})\s*[\[({]{1,2}\s*([0-9]{1,2})\s*[.,]([0-9]{2})\s*[%％x×k]?\s*[\])}]{1,3}\s*$").unwrap()
});

fn parse_total(raw: &str, total: Option<u64>) -> Option<Value> {
    parse(raw).or_else(|| {
        let total = total?;
        let fields = RECOVER_EXP.captures(raw)?;
        let value = (
            fields[1].replace(',', "").parse().ok()?,
            fields[2].parse::<u16>().ok()? * 100 + fields[3].parse::<u16>().ok()?,
        );
        consistent(value, total).then_some(value)
    })
}

#[derive(Clone, Copy)]
enum Filter {
    Color,
    Gray,
    Neutral,
}

fn enhance(image: &RgbImage, filter: Filter) -> RgbImage {
    if matches!(filter, Filter::Color) {
        return image.clone();
    }
    let raw = image.as_raw();
    let mut pixels = Vec::with_capacity(raw.len() / 3);
    let (mut low, mut high) = (255u8, 0u8);
    for rgb in raw.chunks_exact(3) {
        let value = match filter {
            Filter::Color => unreachable!(),
            Filter::Gray => {
                ((u32::from(rgb[0]) * 299 + u32::from(rgb[1]) * 587 + u32::from(rgb[2]) * 114 + 500)
                    / 1000) as u8
            }
            Filter::Neutral => rgb[0].min(rgb[1]).min(rgb[2]),
        };
        low = low.min(value);
        high = high.max(value);
        pixels.push(value);
    }
    let lut: [u8; 256] = if high == low {
        std::array::from_fn(|v| v as u8)
    } else {
        let span = u16::from(high - low);
        std::array::from_fn(|v| {
            let val = v as u8;
            if val < low {
                0
            } else if val >= high {
                255
            } else {
                (u16::from(val - low) * 255 / span) as u8
            }
        })
    };
    let mut out = vec![0u8; raw.len()];
    for (value, dst) in pixels.into_iter().zip(out.chunks_exact_mut(3)) {
        let mapped = lut[usize::from(value)];
        dst[0] = mapped;
        dst[1] = mapped;
        dst[2] = mapped;
    }
    RgbImage::from_raw(image.width(), image.height(), out).unwrap()
}

fn effective_scale(height: u32, scale: u32) -> u32 {
    // Cap upscaling on high-DPI / Retina macOS crops (already 2x taller) so we do not
    // inflate 54px crops to 216px before the 48px-tall recognizer immediately shrinks them.
    let target_h = if scale >= 4 { 120.0 } else { 80.0 };
    ((target_h / f64::from(height.max(1))).round() as u32).clamp(1, scale)
}

fn prepare(image: &RgbImage, filter: Filter, scale: u32) -> RgbImage {
    let eff = effective_scale(image.height(), scale);
    let enhanced: Cow<'_, RgbImage> = match filter {
        Filter::Color => Cow::Borrowed(image),
        other => Cow::Owned(enhance(image, other)),
    };
    let enlarged: Cow<'_, RgbImage> = if eff > 1 {
        Cow::Owned(imageops::resize(
            enhanced.as_ref(),
            image.width() * eff,
            image.height() * eff,
            imageops::FilterType::CatmullRom,
        ))
    } else {
        enhanced
    };
    let margin = scale * 5;
    let dst_w = enlarged.width() + 2 * margin;
    let dst_h = enlarged.height() + 2 * margin;
    let mut out = vec![0u8; dst_w as usize * dst_h as usize * 3];
    let src_stride = enlarged.width() as usize * 3;
    let dst_stride = dst_w as usize * 3;
    let x_off = margin as usize * 3;
    let src_raw = enlarged.as_raw();
    for y in 0..enlarged.height() as usize {
        let s = y * src_stride;
        let d = (y + margin as usize) * dst_stride + x_off;
        out[d..d + src_stride].copy_from_slice(&src_raw[s..s + src_stride]);
    }
    RgbImage::from_raw(dst_w, dst_h, out).unwrap()
}

struct Reading {
    raw: String,
    confidence: f64,
    value: Option<Value>,
}

fn read_variant(
    model: &mut Model,
    image: &RgbImage,
    filter: Filter,
    scale: u32,
    minimum_width: usize,
    total: Option<u64>,
) -> Result<Reading, Failure> {
    let (raw, confidence) = model.read(&prepare(image, filter, scale), minimum_width)?;
    let value = parse_total(&raw, total);
    Ok(Reading {
        raw,
        confidence,
        value,
    })
}

fn consistent((exp, basis_points): Value, total: u64) -> bool {
    exp < total
        && (u128::from(exp) * 10_000).abs_diff(u128::from(basis_points) * u128::from(total))
            <= 2 * u128::from(total)
}

fn pair(readings: &[Reading], threshold: f64, total: Option<u64>) -> Option<(Value, f64, String)> {
    for (index, first) in readings.iter().enumerate() {
        let Some(value) = first.value else { continue };
        if first.confidence < threshold || total.is_some_and(|total| !consistent(value, total)) {
            continue;
        }
        if let Some(second) = readings[index + 1..]
            .iter()
            .find(|other| other.value == Some(value) && other.confidence >= threshold)
        {
            return Some((
                value,
                first.confidence.min(second.confidence),
                first.raw.clone(),
            ));
        }
    }
    None
}

// A missing or doubled bracket can corroborate a strict reading from
// another model. It can never supply a value on its own.
static SUPPORT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)^\s*EXP[.:]?\s*([0-9]{1,12})(?:\s*[\[({]{1,2}\s*|\s+)([0-9]{1,2})[.,]([0-9]{2})\s*[%％xX×]\s*[\])}]{0,3}\s*$").unwrap()
});

fn supporting_value(raw: &str) -> Option<Value> {
    let fields = SUPPORT.captures(raw)?;
    let exp = fields[1].parse().ok()?;
    let integer = fields[2].parse::<u16>().ok()?;
    let decimal = fields[3].parse::<u16>().ok()?;
    Some((exp, integer * 100 + decimal))
}

fn cross_model(medium: &Reading, fast: &[Reading], total: u64) -> Option<(Value, f64, String)> {
    let value = medium.value.or_else(|| supporting_value(&medium.raw))?;
    if medium.confidence < 0.88 || !consistent(value, total) {
        return None;
    }
    for entry in fast {
        if entry.confidence < 0.88 || (medium.value.is_none() && entry.value.is_none()) {
            continue;
        }
        if entry.value.or_else(|| supporting_value(&entry.raw)) == Some(value) {
            let raw = if medium.value.is_some() {
                &medium.raw
            } else {
                &entry.raw
            };
            return Some((value, medium.confidence.min(entry.confidence), raw.clone()));
        }
    }
    None
}

// Last resort after the votes above: "%" may come back as "X"/"×", brackets may
// vanish, and "[" may turn into "|" or a leading "1" ("154.47×"). Digits are
// never added or removed, and the level total must agree with the result.
static DIGITS: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)^\s*(?:EXP[.:]?\s*)?((?:[0-9]{1,3}(?:,[0-9]{3})+)|[0-9]{1,12})(?:\s+[\[({|]{0,2}|[\[({|]{1,2})\s*([0-9]{1,3})\s*[.,]([0-9]{2})\s*[%％xX×kK]?\s*[\])}]{0,3}\s*$").unwrap()
});

fn digit_value(raw: &str, total: u64) -> Option<Value> {
    let fields = DIGITS.captures(raw)?;
    let exp = fields[1].replace(',', "").parse().ok()?;
    let integer = &fields[2];
    let decimal = fields[3].parse::<u16>().ok()?;
    let candidates = match (integer.len(), integer.starts_with('1')) {
        (3, true) => vec![&integer[1..]],
        (3, false) => vec![],
        (2, true) => vec![integer, &integer[1..]],
        _ => vec![integer],
    };
    let agreeing: Vec<Value> = candidates
        .into_iter()
        .filter_map(|candidate| Some((exp, candidate.parse::<u16>().ok()? * 100 + decimal)))
        .filter(|&value| consistent(value, total))
        .collect();
    (agreeing.len() == 1).then(|| agreeing[0])
}

fn digit_consensus(readings: &[Reading], total: u64) -> Option<(Value, f64, String)> {
    let mut matching: Vec<(Value, &Reading)> = Vec::new();
    for entry in readings.iter().filter(|entry| entry.confidence >= 0.85) {
        if let Some(value) = digit_value(&entry.raw, total) {
            if matching.first().is_some_and(|(found, _)| *found != value) {
                return None;
            }
            matching.push((value, entry));
        }
    }
    if matching.len() < 2 {
        return None;
    }
    let confidence = matching
        .iter()
        .map(|(_, entry)| entry.confidence)
        .fold(1.0, f64::min);
    Some((matching[0].0, confidence, matching[0].1.raw.clone()))
}

struct Models {
    medium: Model,
    fast: Option<Model>,
    last_scored: Vec<(String, f64)>,
}

impl Models {
    fn read_exp(
        &mut self,
        image: &RgbImage,
        total: Option<u64>,
        allow_fast: bool,
    ) -> Result<LineResult, Failure> {
        self.last_scored.clear();
        let mut fast_readings = Vec::new();
        if let (Some(fast), Some(total)) = (self.fast.as_mut().filter(|_| allow_fast), total) {
            let color = read_variant(fast, image, Filter::Color, 2, 0, Some(total))?;
            let (second, third) = contrast_order(&color.raw);
            fast_readings.push(color);
            fast_readings.push(read_variant(fast, image, second, 2, 0, Some(total))?);
            if let Some(accepted) = pair(&fast_readings, 0.92, Some(total)) {
                return Ok(format_result(Some(accepted), fast_readings));
            }
            fast_readings.push(read_variant(fast, image, third, 2, 0, Some(total))?);
            if let Some(accepted) = pair(&fast_readings, 0.92, Some(total)) {
                return Ok(format_result(Some(accepted), fast_readings));
            }
        }

        let mut readings = Vec::new();
        let minimum_width = if fast_readings.is_empty() { 320 } else { 0 };
        let color = read_variant(
            &mut self.medium,
            image,
            Filter::Color,
            4,
            minimum_width,
            total,
        )?;
        let (second, third) = contrast_order(&color.raw);
        readings.push(color);
        if !fast_readings.is_empty()
            && readings
                .iter()
                .chain(&fast_readings)
                .all(|entry| !contains_digits(&entry.raw))
        {
            self.last_scored = scored_readings(&readings);
            readings.extend(fast_readings);
            return Ok(format_result(None, readings));
        }
        for filter in [Some(second), Some(third), None] {
            let accepted = pair(&readings, 0.85, total).or_else(|| {
                total.and_then(|total| {
                    readings
                        .iter()
                        .find_map(|entry| cross_model(entry, &fast_readings, total))
                })
            });
            if accepted.is_some() {
                self.last_scored = scored_readings(&readings);
                readings.extend(fast_readings);
                return Ok(format_result(accepted, readings));
            }
            if let Some(filter) = filter {
                readings.push(read_variant(
                    &mut self.medium,
                    image,
                    filter,
                    4,
                    minimum_width,
                    total,
                )?);
            }
        }
        if let Some(total) = total.filter(|_| !fast_readings.is_empty()) {
            let extra = read_variant(&mut self.medium, image, Filter::Gray, 2, 0, Some(total))?;
            let accepted = cross_model(&extra, &fast_readings, total);
            readings.push(extra);
            if accepted.is_some() {
                self.last_scored = scored_readings(&readings);
                readings.extend(fast_readings);
                return Ok(format_result(accepted, readings));
            }

            // Some short glyphs are clipped by the compact input tensor.
            // Retry at the legacy width if any view saw plausible EXP fields.
            let plausible = readings.iter().chain(&fast_readings).any(|entry| {
                entry
                    .value
                    .or_else(|| supporting_value(&entry.raw))
                    .is_some_and(|value| consistent(value, total))
            });
            let padded_width = retry_padded_width(image);
            if plausible && padded_width.next_multiple_of(4) < 320 {
                let mut wide = Vec::new();
                for filter in [Filter::Color, second, third] {
                    wide.push(read_variant(
                        &mut self.medium,
                        image,
                        filter,
                        4,
                        320,
                        Some(total),
                    )?);
                    let accepted = pair(&wide, 0.85, Some(total))
                        .or_else(|| cross_model(wide.last().unwrap(), &fast_readings, total));
                    if accepted.is_some() {
                        readings.extend(wide);
                        self.last_scored = scored_readings(&readings);
                        readings.extend(fast_readings);
                        return Ok(format_result(accepted, readings));
                    }
                }
                readings.extend(wide);
            }
        }
        self.last_scored = scored_readings(&readings);
        let accepted = total.and_then(|total| digit_consensus(&readings, total));
        readings.extend(fast_readings);
        Ok(format_result(accepted, readings))
    }
}

fn scored_readings(readings: &[Reading]) -> Vec<(String, f64)> {
    readings
        .iter()
        .map(|entry| (entry.raw.clone(), entry.confidence))
        .collect()
}

fn retry_padded_width(image: &RgbImage) -> usize {
    let eff = effective_scale(image.height(), 4);
    (48.0 * f64::from(image.width() * eff + 40) / f64::from(image.height() * eff + 40)).ceil()
        as usize
}

fn contains_digits(raw: &str) -> bool {
    raw.as_bytes().iter().any(u8::is_ascii_digit)
}

fn contrast_order(raw: &str) -> (Filter, Filter) {
    if LABEL.is_match(raw) {
        (Filter::Gray, Filter::Neutral)
    } else {
        (Filter::Neutral, Filter::Gray)
    }
}

fn format_result(accepted: Option<(Value, f64, String)>, readings: Vec<Reading>) -> LineResult {
    let variants = readings.iter().map(|entry| entry.raw.clone()).collect();
    if let Some(((exp, percent), confidence, raw)) = accepted {
        return (
            Some((exp, f64::from(percent) / 100.0)),
            confidence,
            raw,
            variants,
        );
    }
    (
        None,
        readings[0].confidence,
        readings[0].raw.clone(),
        variants,
    )
}

#[pyclass]
struct Recognizer {
    models: Mutex<Models>,
}

#[pymethods]
impl Recognizer {
    #[cfg(target_os = "macos")]
    #[staticmethod]
    fn shared(medium: (Session, String), fast: Option<(Session, String)>) -> Self {
        Self {
            models: Mutex::new(Models {
                medium: Model::from_dictionary(medium),
                fast: fast.map(Model::from_dictionary),
                last_scored: Vec::new(),
            }),
        }
    }

    #[cfg(not(target_os = "macos"))]
    #[new]
    fn new(runtime: &str, medium: &str, fast: Option<&str>) -> PyResult<Self> {
        let environment = ENVIRONMENT
            .get_or_init(|| {
                ort::init_from(runtime)
                    .map_err(|error| error.to_string())?
                    .with_telemetry(false)
                    .build()
                    .map_err(|error| error.to_string())
            })
            .as_ref()
            .map_err(|error| PyRuntimeError::new_err(error.clone()))?;
        let medium = Model::load(environment, Path::new(medium), 2).map_err(runtime_error)?;
        let fast = fast
            .map(|file| Model::load(environment, Path::new(file), 1))
            .transpose()
            .map_err(runtime_error)?;
        Ok(Self {
            models: Mutex::new(Models {
                medium,
                fast,
                last_scored: Vec::new(),
            }),
        })
    }

    fn last_scored_readings(&self, py: Python<'_>) -> PyResult<Vec<(String, f64)>> {
        // A reader holding this mutex may need to reattach for inference.
        py.detach(|| {
            self.models
                .lock()
                .map(|models| models.last_scored.clone())
                .map_err(|_| PyRuntimeError::new_err("OCR session poisoned"))
        })
    }

    fn text(&self, py: Python<'_>, rgb: &[u8], width: u32, height: u32) -> PyResult<(String, f64)> {
        let image = from_rgb(rgb, width, height)?;
        py.detach(|| {
            self.models
                .lock()
                .map_err(|_| "OCR session poisoned".into())
                .and_then(|mut model| model.medium.read(&image, 320))
        })
        .map_err(runtime_error)
    }

    fn text_fast(
        &self,
        py: Python<'_>,
        rgb: &[u8],
        width: u32,
        height: u32,
    ) -> PyResult<Option<(String, f64)>> {
        let image = from_rgb(rgb, width, height)?;
        py.detach(|| {
            self.models
                .lock()
                .map_err(|_| "OCR session poisoned".into())
                .and_then(|mut model| match model.fast.as_mut() {
                    Some(fast) => fast.read(&image, 320).map(Some),
                    None => Ok(None),
                })
        })
        .map_err(runtime_error)
    }

    #[pyo3(signature = (rgb, width, height, total=None, allow_fast=true))]
    fn experience(
        &self,
        py: Python<'_>,
        rgb: &[u8],
        width: u32,
        height: u32,
        total: Option<u64>,
        allow_fast: bool,
    ) -> PyResult<LineResult> {
        let image = from_rgb(rgb, width, height)?;
        py.detach(|| {
            self.models
                .lock()
                .map_err(|_| "OCR session poisoned".into())
                .and_then(|mut model| model.read_exp(&image, total, allow_fast))
        })
        .map_err(runtime_error)
    }
}

fn from_rgb(rgb: &[u8], width: u32, height: u32) -> PyResult<RgbImage> {
    if width == 0
        || height == 0
        || width > 4096
        || height > 1024
        || rgb.len() != width as usize * height as usize * 3
    {
        return Err(PyValueError::new_err("invalid RGB dimensions"));
    }
    Ok(RgbImage::from_raw(width, height, rgb.to_vec()).unwrap())
}

fn runtime_error(error: Failure) -> PyErr {
    PyRuntimeError::new_err(error.to_string())
}

#[pymodule]
fn _planet_ocr(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Recognizer>()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use image::Rgb;

    #[test]
    fn python_parser_noise_requires_a_matching_total() {
        let cases = [
            ("1234[(50.04%]", 2466, (1234, 5004)),
            ("1234[41 .59%]", 2967, (1234, 4159)),
            ("43458794[15.55k]", 279_339_693, (43_458_794, 1555)),
            ("43458794[15.55K]", 279_339_693, (43_458_794, 1555)),
        ];
        for (raw, total, value) in cases {
            assert_eq!(parse_total(raw, None), None, "{raw}");
            assert_eq!(parse_total(raw, Some(total)), Some(value), "{raw}");
            assert_eq!(parse_total(raw, Some(total * 2)), None, "{raw}");
            assert_eq!(digit_value(raw, total), Some(value), "{raw}");
        }
    }

    #[test]
    fn linear_resize_preserves_point_samples_when_downsampling() {
        let image = RgbImage::from_fn(4, 1, |x, _| Rgb([if x == 1 { 255 } else { 0 }; 3]));
        let resized = resize_linear(&image, 2, 1);
        assert_eq!(resized[(0, 0)], Rgb([128; 3]));
        assert_eq!(resized[(1, 0)], Rgb([0; 3]));
    }

    #[test]
    fn parses_hud_without_inventing_punctuation_or_digits() {
        assert_eq!(parse("EXP. 285072805 [56.75%"), Some((285072805, 5675)));
        assert_eq!(parse("188,784,387[41,81X]"), Some((188784387, 4181)));
        assert_eq!(parse("188784387[41.81%"), None);
        assert_eq!(parse("EXP 188 784387 [41.81%]"), None);
        assert_eq!(parse("EXP 188784387 [100.00%]"), None);
    }

    #[test]
    fn rejects_agreement_at_wrong_percentage() {
        let votes = [
            Reading {
                raw: "EXP 1234 [10.00%]".into(),
                confidence: 0.97,
                value: Some((1234, 1000)),
            },
            Reading {
                raw: "EXP 1234 [10.00%]".into(),
                confidence: 0.97,
                value: Some((1234, 1000)),
            },
        ];
        assert!(pair(&votes, 0.92, Some(12_340)).is_some());
        assert!(pair(&votes, 0.92, Some(11_000)).is_none());
    }

    #[test]
    fn weak_punctuation_only_corroborates_a_strict_reading() {
        let weak = Reading {
            raw: "EXP 1234 10.00×".into(),
            confidence: 0.95,
            value: None,
        };
        let strict = Reading {
            raw: "EXP 1234 [10.00%]".into(),
            confidence: 0.96,
            value: Some((1234, 1000)),
        };
        assert!(cross_model(&weak, std::slice::from_ref(&weak), 12_340).is_none());
        assert!(cross_model(&strict, std::slice::from_ref(&weak), 12_340).is_some());
        assert!(cross_model(&strict, std::slice::from_ref(&weak), 11_000).is_none());
        assert_eq!(supporting_value("123410.00%"), None);
    }

    fn weak_reads(raws: &[&str], confidence: f64) -> Vec<Reading> {
        raws.iter()
            .map(|raw| Reading {
                raw: (*raw).into(),
                confidence,
                value: parse(raw),
            })
            .collect()
    }

    // Real OCR triples from saved verification frames: digits agree, punctuation does not.
    #[test]
    fn matching_digits_survive_percent_and_bracket_noise() {
        let cases: [(&[&str], u64, Value); 5] = [
            (
                &[
                    "EXP 327024626 [68.67%]",
                    "EXP 327024626 [68.67X",
                    "EXP 327024626 68.67X",
                ],
                476_248_760,
                (327_024_626, 6867),
            ),
            (
                &[
                    "EXP 356500050 [74.86",
                    "EXP 356500050 [74.86]",
                    "EXP 356500050 74.86",
                ],
                476_248_760,
                (356_500_050, 7486),
            ),
            (
                &[
                    "EXP 338192007 [54.38X",
                    "EXP 338192007 [54.38X",
                    "EXP 338192007 54.38X",
                ],
                621_848_316,
                (338_192_007, 5438),
            ),
            (
                &[
                    "EXP 338720637 [54.47×",
                    "EXP 338720637 [54.47×",
                    "EXP 338720637 154.47×",
                ],
                621_848_316,
                (338_720_637, 5447),
            ),
            (
                &[
                    "EXP 347147565 [55.83×]",
                    "EXP 347147565 [55.83×",
                    "EXP 347147565 |55.83×",
                ],
                621_848_316,
                (347_147_565, 5583),
            ),
        ];
        for (raws, total, value) in cases {
            let accepted = digit_consensus(&weak_reads(raws, 0.93), total);
            assert_eq!(accepted.map(|(found, _, _)| found), Some(value), "{raws:?}");
        }
    }

    #[test]
    fn digit_consensus_needs_total_two_reads_and_confidence() {
        let noisy = [
            "EXP 338192007 [54.38X",
            "EXP 338192007 [54.38X",
            "EXP 338192007 54.38X",
        ];
        assert!(digit_consensus(&weak_reads(&noisy, 0.93), 29_715_818).is_none());
        assert!(digit_consensus(&weak_reads(&noisy, 0.80), 621_848_316).is_none());
        let single = ["EXP 338192007 [54.38X", "EXP 338192OO7 [54.38X", "garbage"];
        assert!(digit_consensus(&weak_reads(&single, 0.93), 621_848_316).is_none());
        let dropped = [
            "EXP 32881886 [94.29X",
            "EXP. 3288188 [94.29X",
            "EXP 3288188 94.29X",
        ];
        assert!(digit_consensus(&weak_reads(&dropped, 0.93), 34_873_700).is_none());
        assert_eq!(digit_value("EXP 107541.94%1", 29_715_818), None);
    }

    #[test]
    fn retina_scale_cap_preserves_1x_and_caps_2x_heights() {
        assert_eq!(effective_scale(27, 4), 4);
        assert_eq!(effective_scale(27, 2), 2);
        assert_eq!(effective_scale(54, 4), 2);
        assert_eq!(effective_scale(54, 2), 1);
        assert_eq!(effective_scale(110, 4), 1);
        assert_eq!(effective_scale(110, 2), 1);
        let retina = RgbImage::from_fn(360, 54, |_, _| Rgb([10, 20, 30]));
        let prepared = prepare(&retina, Filter::Color, 4);
        assert_eq!((prepared.width(), prepared.height()), (360 * 2 + 40, 54 * 2 + 40));
        assert!(retry_padded_width(&retina) < 320);
    }

    fn consensus_excluding_fast(
        medium: &[Reading],
        fast: &[Reading],
        total: u64,
    ) -> (Option<(Value, f64, String)>, Vec<Reading>) {
        let accepted = digit_consensus(medium, total);
        let mut combined = Vec::with_capacity(medium.len() + fast.len());
        combined.extend(
            medium
                .iter()
                .map(|r| Reading { raw: r.raw.clone(), confidence: r.confidence, value: r.value }),
        );
        combined.extend(
            fast.iter()
                .map(|r| Reading { raw: r.raw.clone(), confidence: r.confidence, value: r.value }),
        );
        (accepted, combined)
    }

    #[test]
    fn fast_readings_neither_trigger_nor_veto_medium_digit_consensus() {
        let total = 621_848_316;
        let medium = vec![
            Reading {
                raw: "EXP 338192007 [54.38%".into(),
                confidence: 0.93,
                value: None,
            },
            Reading {
                raw: "EXP 338192007 [54.38%".into(),
                confidence: 0.93,
                value: None,
            },
        ];
        let conflicting_fast = vec![Reading {
            raw: "EXP 338192003 [54.38%".into(),
            confidence: 0.87,
            value: None,
        }];
        let (accepted, combined) = consensus_excluding_fast(&medium, &conflicting_fast, total);
        assert_eq!(
            accepted.as_ref().map(|(v, _, _)| *v),
            Some((338_192_007, 5438))
        );
        // Combined slice would have failed consensus; medium-only must succeed.
        assert!(digit_consensus(&combined, total).is_none());

        // Fast-only rejected <0.92 reads must not trigger consensus when medium disagrees.
        let weak_fast = weak_reads(&["EXP 338192007 [54.38%", "EXP 338192007 54.38%"], 0.87);
        let single_medium = weak_reads(&["garbage"], 0.90);
        let (accepted_weak, _) = consensus_excluding_fast(&single_medium, &weak_fast, total);
        assert!(accepted_weak.is_none());
    }

    #[test]
    fn decodes_ctc_blank_and_duplicate_tokens() {
        let chars = vec!["".to_owned(), "1".to_owned(), "2".to_owned()];
        let steps = [
            0.0, 0.9, 0.1, 0.0, 0.8, 0.2, 0.9, 0.1, 0.0, 0.0, 0.9, 0.1, 0.0, 0.1, 0.9,
        ];
        assert_eq!(decode(&steps, &chars, |v| *v), ("112".to_owned(), 0.9));
    }

    #[test]
    fn linear_resize_lut_matches_reference_formula() {
        fn ref_coord(index: u32, source: u32, target: u32) -> (u32, u32, i64) {
            let position = (f64::from(index) + 0.5) * f64::from(source) / f64::from(target) - 0.5;
            let left = position.floor();
            let fraction = ((position - left) * 2048.0).round_ties_even() as i64;
            (
                left.max(0.0).min(f64::from(source - 1)) as u32,
                (left + 1.0).max(0.0).min(f64::from(source - 1)) as u32,
                fraction,
            )
        }
        fn ref_resize(image: &RgbImage, width: u32, height: u32) -> RgbImage {
            RgbImage::from_fn(width, height, |x, y| {
                let (x0, x1, fx) = ref_coord(x, image.width(), width);
                let (y0, y1, fy) = ref_coord(y, image.height(), height);
                Rgb(std::array::from_fn(|c| {
                    let top = i64::from(image[(x0, y0)][c]) * (2048 - fx)
                        + i64::from(image[(x1, y0)][c]) * fx;
                    let bottom = i64::from(image[(x0, y1)][c]) * (2048 - fx)
                        + i64::from(image[(x1, y1)][c]) * fx;
                    ((top * (2048 - fy) + bottom * fy + (1 << 21)) >> 22) as u8
                }))
            })
        }

        for (sw, sh, dw, dh) in [(17, 11, 13, 7), (5, 3, 12, 8), (73, 29, 119, 48)] {
            let src = RgbImage::from_fn(sw, sh, |x, y| {
                Rgb([
                    ((x * 37 + y * 13) % 256) as u8,
                    ((x * 19 + y * 53 + 7) % 256) as u8,
                    ((x * 11 + y * 29 + 91) % 256) as u8,
                ])
            });
            assert_eq!(
                resize_linear(&src, dw, dh).as_raw(),
                ref_resize(&src, dw, dh).as_raw(),
                "mismatch for {sw}x{sh} -> {dw}x{dh}"
            );
        }
    }

    #[test]
    fn enhance_lut_matches_reference_formula() {
        fn ref_enhance(image: &RgbImage, filter: Filter) -> RgbImage {
            if matches!(filter, Filter::Color) {
                return image.clone();
            }
            let mut pixels = Vec::with_capacity((image.width() * image.height()) as usize);
            let (mut low, mut high) = (255, 0);
            for &Rgb([r, g, b]) in image.pixels() {
                let value = match filter {
                    Filter::Color => unreachable!(),
                    Filter::Gray => {
                        ((u32::from(r) * 299 + u32::from(g) * 587 + u32::from(b) * 114 + 500)
                            / 1000) as u8
                    }
                    Filter::Neutral => r.min(g).min(b),
                };
                low = low.min(value);
                high = high.max(value);
                pixels.push(value);
            }
            RgbImage::from_fn(image.width(), image.height(), |x, y| {
                let value = pixels[(y * image.width() + x) as usize];
                let mapped = if high == low {
                    value
                } else {
                    (u16::from(value - low) * 255 / u16::from(high - low)) as u8
                };
                Rgb([mapped; 3])
            })
        }

        let varied = RgbImage::from_fn(29, 13, |x, y| {
            Rgb([
                ((x * 41 + y * 17 + 20) % 230) as u8,
                ((x * 23 + y * 31 + 10) % 220) as u8,
                ((x * 13 + y * 47 + 15) % 240) as u8,
            ])
        });
        let flat = RgbImage::from_fn(8, 5, |_, _| Rgb([77, 77, 77]));
        for img in [&varied, &flat] {
            for filter in [Filter::Color, Filter::Gray, Filter::Neutral] {
                assert_eq!(
                    enhance(img, filter).as_raw(),
                    ref_enhance(img, filter).as_raw()
                );
            }
        }
    }

    #[test]
    fn fused_nchw_resize_matches_reference() {
        for (sw, sh, rw, pw, dh) in [(73, 29, 119, 120, 48), (180, 27, 320, 320, 48), (40, 20, 96, 320, 48)] {
            let src = RgbImage::from_fn(sw, sh, |x, y| {
                Rgb([
                    ((x * 37 + y * 13) % 256) as u8,
                    ((x * 19 + y * 53 + 7) % 256) as u8,
                    ((x * 11 + y * 29 + 91) % 256) as u8,
                ])
            });
            let fused = resize_linear_to_nchw(&src, rw, pw, dh);
            let resized = resize_linear(&src, rw as u32, dh as u32);
            let plane = dh * pw;
            let norm = &*NORM_LUT;
            let mut expected = vec![0.0_f32; 3 * plane];
            let (r_p, gb_p) = expected.split_at_mut(plane);
            let (g_p, b_p) = gb_p.split_at_mut(plane);
            for (y, row) in resized.as_raw().chunks_exact(rw * 3).enumerate() {
                let dst_offset = y * pw;
                for (x, rgb) in row.chunks_exact(3).enumerate() {
                    r_p[dst_offset + x] = norm[usize::from(rgb[0])];
                    g_p[dst_offset + x] = norm[usize::from(rgb[1])];
                    b_p[dst_offset + x] = norm[usize::from(rgb[2])];
                }
            }
            assert_eq!(fused, expected, "mismatch for {sw}x{sh} -> {rw}/{pw}x{dh}");
        }
    }
}
