//! Backend DXGI Desktop Duplication (`core/capture_dxgi.py`), COM por vtable
//! sin crates extra: `d3d11.dll`/`dxgi.dll` se cargan en caliente (como
//! `ctypes.WinDLL`), asi que su ausencia es un error recuperable, no un fallo
//! de arranque.
//!
//! Entrega lo mismo que la ruta GDI: una banda BGRA reducida por lado con el
//! mismo muestreo que StretchBlt COLORONCOLOR (`src = floor((2i+1)*src/(2*dst))`),
//! de modo que sale identica bit a bit. Solo se copian a CPU las franjas del
//! borde (CopySubresourceRegion); AcquireNextFrame(0) y Map(DO_NOT_WAIT) no
//! bloquean nunca al hilo de captura; sin frame nuevo se reutiliza la ultima banda.
//!
//! Recuperacion (logs solo en transiciones): ACCESS_LOST -> recrear duplicacion;
//! DEVICE_REMOVED/RESET/HUNG/INVALID_CALL -> recrear device con backoff;
//! E_ACCESSDENIED/NOT_CURRENTLY_AVAILABLE/UNSUPPORTED -> backoff. Mientras no
//! entrega, `grab_bands` devuelve `false` y la fuente usa GDI para ese frame.
//! Posicion del monitor revalidada cada 1 s durante 10 s tras crear la sesion
//! (bug real ya corregido: capturaba la pantalla equivocada) y luego cada 10 s.

use crate::capture::{Band, Bands, Req};
use crate::device::LogFn;
use std::ffi::c_void;
use std::time::{Duration, Instant};
use windows_sys::Win32::Foundation::{HMODULE, POINT, RECT};
use windows_sys::Win32::System::LibraryLoader::{GetProcAddress, LoadLibraryW};
use windows_sys::core::GUID;

type Hr = i32;
const S_OK: u32 = 0;
const DXGI_ERROR_INVALID_CALL: u32 = 0x887A0001;
const DXGI_ERROR_UNSUPPORTED: u32 = 0x887A0004;
const DXGI_ERROR_DEVICE_REMOVED: u32 = 0x887A0005;
const DXGI_ERROR_DEVICE_HUNG: u32 = 0x887A0006;
const DXGI_ERROR_DEVICE_RESET: u32 = 0x887A0007;
const DXGI_ERROR_WAS_STILL_DRAWING: u32 = 0x887A000A;
const DXGI_ERROR_NOT_CURRENTLY_AVAILABLE: u32 = 0x887A0022;
const DXGI_ERROR_ACCESS_LOST: u32 = 0x887A0026;
const DXGI_ERROR_WAIT_TIMEOUT: u32 = 0x887A0027;
const DXGI_ERROR_SESSION_DISCONNECTED: u32 = 0x887A0028;
const E_ACCESSDENIED: u32 = 0x80070005;

fn u(hr: Hr) -> u32 {
    hr as u32
}

fn hr_name(hr: u32) -> String {
    match hr {
        DXGI_ERROR_INVALID_CALL => "INVALID_CALL".into(),
        DXGI_ERROR_UNSUPPORTED => "UNSUPPORTED".into(),
        DXGI_ERROR_DEVICE_REMOVED => "DEVICE_REMOVED".into(),
        DXGI_ERROR_DEVICE_HUNG => "DEVICE_HUNG".into(),
        DXGI_ERROR_DEVICE_RESET => "DEVICE_RESET".into(),
        DXGI_ERROR_NOT_CURRENTLY_AVAILABLE => "NOT_CURRENTLY_AVAILABLE".into(),
        DXGI_ERROR_ACCESS_LOST => "ACCESS_LOST".into(),
        DXGI_ERROR_SESSION_DISCONNECTED => "SESSION_DISCONNECTED".into(),
        E_ACCESSDENIED => "E_ACCESSDENIED".into(),
        _ => format!("0x{hr:08X}"),
    }
}

fn is_device_lost(hr: u32) -> bool {
    matches!(
        hr,
        DXGI_ERROR_DEVICE_REMOVED | DXGI_ERROR_DEVICE_HUNG | DXGI_ERROR_DEVICE_RESET | DXGI_ERROR_INVALID_CALL
    )
}

// Indices de vtable (verificados contra dxgi.h / dxgi1_2.h / d3d11.h)
const QI: usize = 0;
const RELEASE: usize = 2;
const FACTORY1_ENUMADAPTERS1: usize = 12;
const ADAPTER_ENUMOUTPUTS: usize = 7;
const OUTPUT_GETDESC: usize = 7;
const OUTPUT1_DUPLICATEOUTPUT: usize = 22;
const DUPL_GETDESC: usize = 7;
const DUPL_ACQUIRENEXTFRAME: usize = 8;
const DUPL_RELEASEFRAME: usize = 14;
const DEVICE_CREATETEXTURE2D: usize = 5;
const CTX_MAP: usize = 14;
const CTX_UNMAP: usize = 15;
const CTX_COPYSUBRESOURCEREGION: usize = 46;
const CTX_FLUSH: usize = 111;

const DXGI_FORMAT_B8G8R8A8_UNORM: u32 = 87;
const DXGI_FORMAT_B8G8R8A8_UNORM_SRGB: u32 = 91;
const D3D11_USAGE_STAGING: u32 = 3;
const D3D11_CPU_ACCESS_READ: u32 = 0x20000;
const D3D11_MAP_READ: u32 = 1;
const D3D11_MAP_FLAG_DO_NOT_WAIT: u32 = 0x100000;
const D3D11_SDK_VERSION: u32 = 7;
const DXGI_MODE_ROTATION_IDENTITY: u32 = 1;

const IID_IDXGIFACTORY1: GUID = GUID::from_u128(0x770aae78_f26f_4dba_a829_253c83d1b387);
const IID_IDXGIOUTPUT1: GUID = GUID::from_u128(0x00cddea8_939b_4b83_a340_a685226666cc);
const IID_ID3D11TEXTURE2D: GUID = GUID::from_u128(0x6f15aaf2_d208_4e89_9ab4_489535d34f9c);

#[repr(C)]
struct OutputDesc {
    device_name: [u16; 32],
    desktop: RECT,
    attached: i32,
    rotation: u32,
    monitor: *mut c_void,
}

#[repr(C)]
#[derive(Default, Clone, Copy)]
struct ModeDesc {
    width: u32,
    height: u32,
    rate_num: u32,
    rate_den: u32,
    format: u32,
    scanline: u32,
    scaling: u32,
}

#[repr(C)]
#[derive(Default, Clone, Copy)]
struct OutDuplDesc {
    mode: ModeDesc,
    rotation: u32,
    in_system_memory: i32,
}

#[repr(C)]
struct FrameInfo {
    last_present_time: i64,
    last_mouse_update_time: i64,
    accumulated_frames: u32,
    rects_coalesced: i32,
    protected_masked: i32,
    pointer_pos: POINT,
    pointer_visible: i32,
    total_metadata: u32,
    pointer_shape: u32,
}

#[repr(C)]
struct Tex2dDesc {
    width: u32,
    height: u32,
    mip_levels: u32,
    array_size: u32,
    format: u32,
    sample_count: u32,
    sample_quality: u32,
    usage: u32,
    bind_flags: u32,
    cpu_access: u32,
    misc: u32,
}

#[repr(C)]
struct D3dBox {
    left: u32,
    top: u32,
    front: u32,
    right: u32,
    bottom: u32,
    back: u32,
}

#[repr(C)]
struct Mapped {
    data: *mut c_void,
    row_pitch: u32,
    depth_pitch: u32,
}

type FnRelease = unsafe extern "system" fn(*mut c_void) -> u32;
type FnQi = unsafe extern "system" fn(*mut c_void, *const GUID, *mut *mut c_void) -> Hr;
type FnEnum = unsafe extern "system" fn(*mut c_void, u32, *mut *mut c_void) -> Hr;
type FnOutDesc = unsafe extern "system" fn(*mut c_void, *mut OutputDesc) -> Hr;
type FnDuplicate = unsafe extern "system" fn(*mut c_void, *mut c_void, *mut *mut c_void) -> Hr;
type FnDuplDesc = unsafe extern "system" fn(*mut c_void, *mut OutDuplDesc);
type FnAcquire = unsafe extern "system" fn(*mut c_void, u32, *mut FrameInfo, *mut *mut c_void) -> Hr;
type FnReleaseFrame = unsafe extern "system" fn(*mut c_void) -> Hr;
type FnCreateTex = unsafe extern "system" fn(*mut c_void, *const Tex2dDesc, *const c_void, *mut *mut c_void) -> Hr;
type FnMap = unsafe extern "system" fn(*mut c_void, *mut c_void, u32, u32, u32, *mut Mapped) -> Hr;
type FnUnmap = unsafe extern "system" fn(*mut c_void, *mut c_void, u32);
type FnCopyRegion =
    unsafe extern "system" fn(*mut c_void, *mut c_void, u32, u32, u32, u32, *mut c_void, u32, *const D3dBox);
type FnFlush = unsafe extern "system" fn(*mut c_void);
type FnCreateDevice = unsafe extern "system" fn(
    *mut c_void,
    i32,
    *mut c_void,
    u32,
    *const i32,
    u32,
    u32,
    *mut *mut c_void,
    *mut i32,
    *mut *mut c_void,
) -> Hr;
type FnCreateFactory1 = unsafe extern "system" fn(*const GUID, *mut *mut c_void) -> Hr;

/// Metodo `idx` de la vtable del objeto COM `obj` (no nulo).
unsafe fn vt<F: Copy>(obj: *mut c_void, idx: usize) -> F {
    // SAFETY: el llamante garantiza un puntero COM vivo; F es un puntero a funcion.
    unsafe {
        let vtbl = *(obj as *const *const usize);
        std::mem::transmute_copy::<usize, F>(&*vtbl.add(idx))
    }
}

fn release(p: &mut *mut c_void) {
    if !p.is_null() {
        // SAFETY: puntero COM propio y vivo.
        unsafe {
            let f: FnRelease = vt(*p, RELEASE);
            f(*p);
        }
        *p = std::ptr::null_mut();
    }
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

fn dev_name(d: &[u16; 32]) -> String {
    let n = d.iter().position(|&c| c == 0).unwrap_or(32);
    String::from_utf16_lossy(&d[..n])
}

/// Indices de muestreo = StretchBlt COLORONCOLOR: `floor((2i+1)*src / (2*max(1,dst)))`.
pub fn sample_index(i: usize, src: usize, dst: usize) -> usize {
    ((2 * i + 1) * src) / (2 * dst.max(1))
}

struct Staging {
    tex: *mut c_void,
    sw: i32,
    sh: i32,
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct Key {
    x: i32,
    y: i32,
    sw: i32,
    sh: i32,
    dw: i32,
    dh: i32,
}

enum Acq {
    Copied,
    NoFrame,
    Error,
}

pub struct Dxgi {
    log: LogFn,
    d3d11: HMODULE,
    dxgi: HMODULE,
    create_device: Option<FnCreateDevice>,
    create_factory: Option<FnCreateFactory1>,
    dev: *mut c_void,
    ctx: *mut c_void,
    dup: *mut c_void,
    out: *mut c_void,
    out_rect: Option<[i32; 4]>,
    out_name: String,
    out_size: (u32, u32),
    fmt: u32,
    staging: [Option<Staging>; 4],
    cache_key: [Option<Key>; 4],
    pending: [Option<Key>; 4],
    /// Bandas muestreadas (la "cache" de Python); solo los lados pedidos son `Some`.
    pub bands: Bands,
    retry_at: Option<Instant>,
    fail_streak: u32,
    last_err: Option<String>,
    ever_ok: bool,
    prev_out: Option<(String, (u32, u32))>,
    out_check: Instant,
    out_fast_until: Instant,
    xs: Vec<usize>,
}

// SAFETY: todas las llamadas ocurren en el hilo de captura (bajo el Mutex de la
// fuente); `release` solo desde otro hilo cuando el de captura ya termino.
unsafe impl Send for Dxgi {}

const BACKOFF: [f64; 4] = [0.5, 1.0, 2.0, 5.0];

impl Dxgi {
    pub fn new(log: LogFn) -> Self {
        let now = Instant::now();
        Dxgi {
            log,
            d3d11: std::ptr::null_mut(),
            dxgi: std::ptr::null_mut(),
            create_device: None,
            create_factory: None,
            dev: std::ptr::null_mut(),
            ctx: std::ptr::null_mut(),
            dup: std::ptr::null_mut(),
            out: std::ptr::null_mut(),
            out_rect: None,
            out_name: String::new(),
            out_size: (0, 0),
            fmt: DXGI_FORMAT_B8G8R8A8_UNORM,
            staging: [None, None, None, None],
            cache_key: [None; 4],
            pending: [None; 4],
            bands: Bands::default(),
            retry_at: None,
            fail_streak: 0,
            last_err: None,
            ever_ok: false,
            prev_out: None,
            out_check: now,
            out_fast_until: now,
            xs: Vec::new(),
        }
    }

    pub fn active(&self) -> bool {
        !self.dup.is_null()
    }

    fn lg(&self, msg: &str, level: &str) {
        (self.log)(msg, level);
    }

    /// Bandas {lado: peticion} -> bandas reducidas en `self.bands`. `false` = usar GDI.
    pub fn grab_bands(&mut self, reqs: &[Option<Req>; 4]) -> bool {
        if reqs.iter().all(Option::is_none) {
            return true;
        }
        let now = Instant::now();
        if self.retry_at.is_some_and(|t| now < t) {
            return false;
        }
        if !self.ensure(reqs) {
            return false;
        }
        let Some(rect) = self.out_rect else { return false };
        let (ox, oy) = (rect[0], rect[1]);
        let mut keys: [Option<Key>; 4] = [None; 4];
        for (i, r) in reqs.iter().enumerate() {
            keys[i] = r.map(|r| Key {
                x: r.sx.saturating_sub(ox),
                y: r.sy.saturating_sub(oy),
                sw: r.sw,
                sh: r.sh,
                dw: r.dw,
                dh: r.dh,
            });
        }
        // Lados ya no pedidos: fuera de la salida
        for (i, k) in keys.iter().enumerate() {
            if k.is_none() {
                *self.bands.slot(i) = None;
                self.cache_key[i] = None;
                self.pending[i] = None;
            }
        }

        // 1) Recoger copias de ticks anteriores que la GPU ya termino
        if self.pending.iter().any(Option::is_some) && !self.collect(&keys, Duration::ZERO) {
            return false;
        }
        // 2) Frame nuevo si el DWM compuso uno (timeout 0 = nunca espera)
        if self.pending.iter().all(Option::is_none) {
            match self.acquire_and_copy(&keys) {
                Acq::Error => return false,
                Acq::NoFrame => {}
                Acq::Copied => {
                    if !self.collect(&keys, Duration::from_millis(4)) {
                        return false;
                    }
                }
            }
        }
        // 3) Bandas: recien leidas o, si no hay frame nuevo, las ultimas
        for (i, k) in keys.iter().enumerate() {
            if let Some(k) = k
                && self.cache_key[i] != Some(*k)
            {
                return false; // sin dato valido aun -> GDI este frame
            }
        }
        self.ever_ok = true;
        if self.fail_streak > 0 {
            self.lg("[DXGI] Captura recuperada", "INFO");
            self.fail_streak = 0;
            self.last_err = None;
        }
        true
    }

    pub fn release(&mut self) {
        for st in self.staging.iter_mut() {
            if let Some(mut s) = st.take() {
                release(&mut s.tex);
            }
        }
        self.cache_key = [None; 4];
        self.pending = [None; 4];
        release(&mut self.dup);
        release(&mut self.out);
        release(&mut self.ctx);
        release(&mut self.dev);
        self.out_rect = None;
    }

    // ---------------------------------------------------------- Inicializacion

    fn ensure(&mut self, reqs: &[Option<Req>; 4]) -> bool {
        let mut l = i64::MAX;
        let mut t = i64::MAX;
        let mut r = i64::MIN;
        let mut b = i64::MIN;
        for q in reqs.iter().flatten() {
            l = l.min(q.sx as i64);
            t = t.min(q.sy as i64);
            r = r.max(q.sx as i64 + q.sw as i64);
            b = b.max(q.sy as i64 + q.sh as i64);
        }
        if self.active() && !self.out_still_valid() {
            self.release();
        }
        if self.active()
            && let Some(o) = self.out_rect
        {
            if o[0] as i64 <= l && o[1] as i64 <= t && o[2] as i64 >= r && o[3] as i64 >= b {
                return true;
            }
            self.lg("[DXGI] La región está en otro monitor: recreando duplicación", "INFO");
            self.release();
        }
        let clamp = |v: i64| v.clamp(i32::MIN as i64, i32::MAX as i64) as i32;
        self.init(clamp(l), clamp(t), clamp(r), clamp(b))
    }

    fn load_libs(&mut self) -> bool {
        if !self.d3d11.is_null() && !self.dxgi.is_null() {
            return true;
        }
        // SAFETY: LoadLibraryW/GetProcAddress con cadenas terminadas en NUL; las firmas
        // transmutadas son las documentadas de D3D11CreateDevice / CreateDXGIFactory1.
        unsafe {
            let d = LoadLibraryW(wide("d3d11.dll").as_ptr());
            let g = LoadLibraryW(wide("dxgi.dll").as_ptr());
            if d.is_null() || g.is_null() {
                return false;
            }
            let cd = GetProcAddress(d, c"D3D11CreateDevice".as_ptr().cast());
            let cf = GetProcAddress(g, c"CreateDXGIFactory1".as_ptr().cast());
            let (Some(cd), Some(cf)) = (cd, cf) else { return false };
            self.d3d11 = d;
            self.dxgi = g;
            self.create_device = Some(std::mem::transmute::<unsafe extern "system" fn() -> isize, FnCreateDevice>(cd));
            self.create_factory =
                Some(std::mem::transmute::<unsafe extern "system" fn() -> isize, FnCreateFactory1>(cf));
        }
        true
    }

    fn init(&mut self, l: i32, t: i32, r: i32, b: i32) -> bool {
        let t_init = Instant::now();
        if !self.load_libs() {
            return self.fail("d3d11/dxgi no disponibles", false, true);
        }
        let (Some(create_device), Some(create_factory)) = (self.create_device, self.create_factory) else {
            return self.fail("d3d11/dxgi no disponibles", false, true);
        };

        let mut factory: *mut c_void = std::ptr::null_mut();
        // SAFETY: llamada FFI con punteros de salida validos.
        let hr = u(unsafe { create_factory(&IID_IDXGIFACTORY1, &mut factory) });
        if hr != S_OK || factory.is_null() {
            return self.fail(&format!("CreateDXGIFactory1 {}", hr_name(hr)), false, false);
        }

        let mut adapter_hit: *mut c_void = std::ptr::null_mut();
        let mut output_hit: *mut c_void = std::ptr::null_mut();
        let mut desc_hit: Option<OutputDesc> = None;
        let mut spans = false;
        // SAFETY: recorrido COM estandar; cada puntero obtenido se libera salvo el elegido.
        unsafe {
            let enum_adapters: FnEnum = vt(factory, FACTORY1_ENUMADAPTERS1);
            let mut ai = 0u32;
            while adapter_hit.is_null() {
                let mut adapter: *mut c_void = std::ptr::null_mut();
                if u(enum_adapters(factory, ai, &mut adapter)) != S_OK || adapter.is_null() {
                    break;
                }
                ai += 1;
                let enum_outputs: FnEnum = vt(adapter, ADAPTER_ENUMOUTPUTS);
                let mut oi = 0u32;
                loop {
                    let mut out: *mut c_void = std::ptr::null_mut();
                    if u(enum_outputs(adapter, oi, &mut out)) != S_OK || out.is_null() {
                        break;
                    }
                    oi += 1;
                    let mut d: OutputDesc = std::mem::zeroed();
                    let get_desc: FnOutDesc = vt(out, OUTPUT_GETDESC);
                    if u(get_desc(out, &mut d)) == S_OK {
                        let rc = d.desktop;
                        if d.attached != 0 && rc.left <= l && rc.top <= t && rc.right >= r && rc.bottom >= b {
                            adapter_hit = adapter;
                            output_hit = out;
                            desc_hit = Some(d);
                            break;
                        }
                        if rc.left < r && rc.right > l && rc.top < b && rc.bottom > t {
                            spans = true;
                        }
                    }
                    release(&mut out);
                }
                if adapter_hit.is_null() {
                    release(&mut adapter);
                }
            }
        }
        release(&mut factory);

        let Some(desc_hit) = desc_hit else {
            let msg = if spans { "la región abarca varios monitores" } else { "ningún monitor contiene la región" };
            return self.fail(msg, true, false);
        };
        if desc_hit.rotation != 0 && desc_hit.rotation != DXGI_MODE_ROTATION_IDENTITY {
            release(&mut output_hit);
            release(&mut adapter_hit);
            let name = dev_name(&desc_hit.device_name);
            return self.fail(&format!("{name} está rotado; DXGI no soportado (se usa GDI)"), true, false);
        }

        let mut out1: *mut c_void = std::ptr::null_mut();
        // SAFETY: QueryInterface sobre el output vivo.
        let hr = u(unsafe {
            let qi: FnQi = vt(output_hit, QI);
            qi(output_hit, &IID_IDXGIOUTPUT1, &mut out1)
        });
        if hr != S_OK || out1.is_null() {
            release(&mut output_hit);
            release(&mut adapter_hit);
            return self.fail(&format!("IDXGIOutput1 no disponible {}", hr_name(hr)), false, true);
        }
        let mut dev: *mut c_void = std::ptr::null_mut();
        let mut ctx: *mut c_void = std::ptr::null_mut();
        let mut fl: i32 = 0;
        // SAFETY: adaptador vivo; punteros de salida validos.
        let hr = u(unsafe {
            create_device(
                adapter_hit,
                0,
                std::ptr::null_mut(),
                0,
                std::ptr::null(),
                0,
                D3D11_SDK_VERSION,
                &mut dev,
                &mut fl,
                &mut ctx,
            )
        });
        if hr != S_OK || dev.is_null() || ctx.is_null() {
            release(&mut out1);
            release(&mut output_hit);
            release(&mut adapter_hit);
            release(&mut dev);
            release(&mut ctx);
            return self.fail(&format!("D3D11CreateDevice {}", hr_name(hr)), false, false);
        }
        self.dev = dev;
        self.ctx = ctx;
        let mut dup: *mut c_void = std::ptr::null_mut();
        // SAFETY: out1 y dev vivos.
        let hr = u(unsafe {
            let f: FnDuplicate = vt(out1, OUTPUT1_DUPLICATEOUTPUT);
            f(out1, self.dev, &mut dup)
        });
        release(&mut out1);
        release(&mut adapter_hit);
        if hr != S_OK || dup.is_null() {
            release(&mut output_hit);
            self.release();
            return self.fail(&format!("DuplicateOutput {}", hr_name(hr)), false, false);
        }
        self.dup = dup;
        self.out = output_hit;

        let mut dd = OutDuplDesc::default();
        // SAFETY: dup vivo.
        unsafe {
            let f: FnDuplDesc = vt(self.dup, DUPL_GETDESC);
            f(self.dup, &mut dd);
        }
        let fmt = dd.mode.format;
        if fmt != DXGI_FORMAT_B8G8R8A8_UNORM && fmt != DXGI_FORMAT_B8G8R8A8_UNORM_SRGB {
            self.release();
            return self.fail(&format!("formato de escritorio {fmt} no soportado"), true, false);
        }
        let rc = desc_hit.desktop;
        self.out_rect = Some([rc.left, rc.top, rc.right, rc.bottom]);
        self.out_name = dev_name(&desc_hit.device_name);
        self.out_size = (dd.mode.width, dd.mode.height);
        self.fmt = fmt;
        let cur = (self.out_name.clone(), self.out_size);
        let ms = t_init.elapsed().as_secs_f64() * 1000.0;
        match &self.prev_out {
            None => self.lg(
                &format!("[DXGI] Sesión de captura creada: {} {}x{} en {ms:.1} ms", cur.0, cur.1.0, cur.1.1),
                "INFO",
            ),
            Some(p) if *p != cur => {
                if p.0 != cur.0 {
                    self.lg(&format!("[DXGI] Cambio de monitor: {} -> {}", p.0, cur.0), "INFO");
                }
                if p.1 != cur.1 {
                    self.lg(
                        &format!("[DXGI] Cambio de resolución: {}x{} → {}x{}", p.1.0, p.1.1, cur.1.0, cur.1.1),
                        "INFO",
                    );
                }
            }
            Some(_) => self.lg(&format!("[DXGI] Sesión de captura recreada en {ms:.1} ms"), "INFO"),
        }
        self.prev_out = Some(cur);
        self.retry_at = None;
        self.session_started();
        true
    }

    /// Sesion recien creada: revalidar la posicion cada 1 s durante 10 s. Es justo
    /// cuando Windows puede estar recolocando monitores (log real: 7 s capturando
    /// la pantalla equivocada). Luego, cada 10 s.
    fn session_started(&mut self) {
        let now = Instant::now();
        self.out_check = now + Duration::from_secs(1);
        self.out_fast_until = now + Duration::from_secs(10);
    }

    /// Un ACCESS_LOST puede recrear la sesion con el escritorio a medio reordenar
    /// (monitor despertando): el output elegido acaba en otro sitio y `out_rect`
    /// queda obsoleto -> se captura la otra pantalla.
    fn out_still_valid(&mut self) -> bool {
        let now = Instant::now();
        if self.out.is_null() || now < self.out_check {
            return true;
        }
        self.out_check = now + if now < self.out_fast_until { Duration::from_secs(1) } else { Duration::from_secs(10) };
        // SAFETY: `out` es un IDXGIOutput vivo (no nulo, comprobado arriba).
        let mut d: OutputDesc = unsafe { std::mem::zeroed() };
        let hr = u(unsafe {
            let f: FnOutDesc = vt(self.out, OUTPUT_GETDESC);
            f(self.out, &mut d)
        });
        if hr != S_OK {
            return false;
        }
        let rc = d.desktop;
        if d.attached != 0 && Some([rc.left, rc.top, rc.right, rc.bottom]) == self.out_rect {
            return true;
        }
        self.lg(
            &format!("[DXGI] {} cambió de posición en el escritorio: recreando duplicación", self.out_name),
            "INFO",
        );
        false
    }

    // ------------------------------------------------------------------ Frame

    fn acquire_and_copy(&mut self, keys: &[Option<Key>; 4]) -> Acq {
        // SAFETY: estructura de salida de AcquireNextFrame, valida a cero.
        let mut info: FrameInfo = unsafe { std::mem::zeroed() };
        let mut res: *mut c_void = std::ptr::null_mut();
        // SAFETY: `dup` vivo (ensure lo garantiza).
        let hr = u(unsafe {
            let f: FnAcquire = vt(self.dup, DUPL_ACQUIRENEXTFRAME);
            f(self.dup, 0, &mut info, &mut res)
        });
        if hr == DXGI_ERROR_WAIT_TIMEOUT {
            return Acq::NoFrame;
        }
        if hr != S_OK || res.is_null() {
            self.on_error("AcquireNextFrame", hr);
            return Acq::Error;
        }
        let mut tex: *mut c_void = std::ptr::null_mut();
        let mut ok = true;
        let result = 'copy: {
            // Solo cambio el puntero: la imagen no es nueva, no copiar
            if info.last_present_time == 0 && self.has_cache(keys) {
                break 'copy Acq::NoFrame;
            }
            // SAFETY: `res` es el recurso adquirido (vivo hasta ReleaseFrame).
            let hr = u(unsafe {
                let qi: FnQi = vt(res, QI);
                qi(res, &IID_ID3D11TEXTURE2D, &mut tex)
            });
            if hr != S_OK || tex.is_null() {
                self.on_error("QueryInterface(Texture2D)", hr);
                ok = false;
                break 'copy Acq::Error;
            }
            // SAFETY: `ctx` vivo.
            let copy: FnCopyRegion = unsafe { vt(self.ctx, CTX_COPYSUBRESOURCEREGION) };
            for (i, k) in keys.iter().enumerate() {
                let Some(k) = k else { continue };
                let (Some(right), Some(bottom)) = (k.x.checked_add(k.sw), k.y.checked_add(k.sh)) else {
                    ok = false;
                    break 'copy Acq::Error;
                };
                if k.x < 0 || k.y < 0 || k.sw <= 0 || k.sh <= 0 || k.dw <= 0 || k.dh <= 0 {
                    ok = false;
                    break 'copy Acq::Error;
                }
                let Some(st) = self.staging_for(i, k.sw, k.sh) else {
                    ok = false;
                    break 'copy Acq::Error;
                };
                let b = D3dBox {
                    left: k.x as u32,
                    top: k.y as u32,
                    front: 0,
                    right: right as u32,
                    bottom: bottom as u32,
                    back: 1,
                };
                // SAFETY: staging y textura vivas; caja dentro del rect del output (ensure).
                unsafe { copy(self.ctx, st, 0, 0, 0, 0, tex, 0, &b) };
                self.pending[i] = Some(*k);
            }
            // SAFETY: `ctx` vivo.
            unsafe {
                let fl: FnFlush = vt(self.ctx, CTX_FLUSH);
                fl(self.ctx);
            }
            Acq::Copied
        };
        release(&mut tex);
        release(&mut res);
        if !self.dup.is_null() {
            // SAFETY: `dup` vivo (on_error puede haberlo liberado: se comprueba arriba).
            let hr2 = u(unsafe {
                let f: FnReleaseFrame = vt(self.dup, DUPL_RELEASEFRAME);
                f(self.dup)
            });
            if ok && hr2 != S_OK && hr2 != DXGI_ERROR_INVALID_CALL {
                self.on_error("ReleaseFrame", hr2);
            }
        }
        result
    }

    fn has_cache(&self, keys: &[Option<Key>; 4]) -> bool {
        (0..4).all(|i| match keys[i] {
            Some(k) => self.cache_key[i] == Some(k),
            None => true,
        })
    }

    /// Lee las staging pendientes sin bloquear (DO_NOT_WAIT). `false` = error ya tratado.
    fn collect(&mut self, keys: &[Option<Key>; 4], wait: Duration) -> bool {
        let deadline = Instant::now() + wait;
        for i in 0..4 {
            let Some(k) = self.pending[i] else { continue };
            let tex = match &self.staging[i] {
                Some(s) if keys[i].is_some() => s.tex,
                _ => {
                    self.pending[i] = None;
                    continue;
                }
            };
            let mut ms = Mapped { data: std::ptr::null_mut(), row_pitch: 0, depth_pitch: 0 };
            // Sondeo cada 0,5 ms (medido en Python: el que antes recoge la copia)
            let hr = loop {
                // SAFETY: ctx y textura staging vivos.
                let hr = u(unsafe {
                    let f: FnMap = vt(self.ctx, CTX_MAP);
                    f(self.ctx, tex, 0, D3D11_MAP_READ, D3D11_MAP_FLAG_DO_NOT_WAIT, &mut ms)
                });
                if hr != DXGI_ERROR_WAS_STILL_DRAWING || Instant::now() >= deadline {
                    break hr;
                }
                std::thread::sleep(Duration::from_micros(500));
            };
            if hr == DXGI_ERROR_WAS_STILL_DRAWING {
                continue; // GPU ocupada: quedarse con la banda anterior; se lee luego
            }
            if hr != S_OK {
                self.on_error("Map", hr);
                return false;
            }
            self.sample_into(i, &k, &ms);
            // SAFETY: la textura esta mapeada (Map devolvio S_OK).
            unsafe {
                let f: FnUnmap = vt(self.ctx, CTX_UNMAP);
                f(self.ctx, tex, 0);
            }
            self.pending[i] = None;
        }
        true
    }

    /// Muestrea la franja mapeada hacia `bands[i]` (mismo mapeo que StretchBlt).
    fn sample_into(&mut self, i: usize, k: &Key, ms: &Mapped) {
        let (sw, sh, dw, dh) = (k.sw as usize, k.sh as usize, k.dw.max(0) as usize, k.dh.max(0) as usize);
        let pitch = ms.row_pitch as usize;
        if ms.data.is_null() || pitch < sw * 4 || sh == 0 || dw == 0 || dh == 0 {
            return;
        }
        // SAFETY: la textura staging tiene al menos `pitch*(sh-1) + sw*4` bytes legibles.
        let src = unsafe { std::slice::from_raw_parts(ms.data as *const u8, pitch * (sh - 1) + sw * 4) };
        self.xs.clear();
        self.xs.extend((0..dw).map(|x| sample_index(x, sw, dw)));
        let band = self.bands.slot(i).get_or_insert_with(Band::default);
        band.resize(dw, dh);
        for y in 0..dh {
            let row = &src[sample_index(y, sh, dh) * pitch..][..sw * 4];
            let dst = &mut band.bgra[y * dw * 4..(y + 1) * dw * 4];
            for (x, d) in dst.as_chunks_mut::<4>().0.iter_mut().enumerate() {
                let o = self.xs[x] * 4;
                d.copy_from_slice(&row[o..o + 4]);
            }
        }
        self.cache_key[i] = Some(*k);
    }

    fn staging_for(&mut self, i: usize, sw: i32, sh: i32) -> Option<*mut c_void> {
        if let Some(s) = &self.staging[i]
            && s.sw == sw
            && s.sh == sh
        {
            return Some(s.tex);
        }
        if let Some(mut s) = self.staging[i].take() {
            release(&mut s.tex);
        }
        let d = Tex2dDesc {
            width: sw as u32,
            height: sh as u32,
            mip_levels: 1,
            array_size: 1,
            format: self.fmt,
            sample_count: 1,
            sample_quality: 0,
            usage: D3D11_USAGE_STAGING,
            bind_flags: 0,
            cpu_access: D3D11_CPU_ACCESS_READ,
            misc: 0,
        };
        let mut tex: *mut c_void = std::ptr::null_mut();
        // SAFETY: `dev` vivo, descripcion valida.
        let hr = u(unsafe {
            let f: FnCreateTex = vt(self.dev, DEVICE_CREATETEXTURE2D);
            f(self.dev, &d, std::ptr::null(), &mut tex)
        });
        if hr != S_OK || tex.is_null() {
            self.on_error("CreateTexture2D", hr);
            return None;
        }
        self.staging[i] = Some(Staging { tex, sw, sh });
        Some(tex)
    }

    // ----------------------------------------------------------------- Errores

    fn on_error(&mut self, wher: &str, hr: u32) {
        let key = format!("hr:{hr:08X}");
        if hr == DXGI_ERROR_ACCESS_LOST {
            // Cambio de modo/resolucion, fullscreen exclusivo, UAC, bloqueo:
            // recrear la duplicacion en el siguiente tick (sin backoff).
            if self.last_err.as_deref() != Some(&key) {
                self.lg("[DXGI] Duplicación perdida (ACCESS_LOST): recreando sesión", "WARNING");
            }
            self.last_err = Some(key);
            self.fail_streak += 1;
            self.release();
            if self.fail_streak > 3 {
                self.schedule_retry();
            }
            return;
        }
        if is_device_lost(hr) {
            if self.last_err.as_deref() != Some(&key) {
                self.lg(
                    &format!("[DXGI] Dispositivo perdido ({} en {wher}): recreando device D3D11", hr_name(hr)),
                    "WARNING",
                );
            }
        } else if self.last_err.as_deref() != Some(&key) {
            self.lg(&format!("[DXGI] Error {} en {wher}", hr_name(hr)), "WARNING");
        }
        self.last_err = Some(key);
        self.fail_streak += 1;
        self.release();
        self.schedule_retry();
    }

    fn fail(&mut self, msg: &str, slow: bool, permanent: bool) -> bool {
        if self.last_err.as_deref() != Some(msg) {
            self.lg(&format!("[DXGI] No disponible: {msg} — fallback GDI"), "WARNING");
        }
        self.last_err = Some(msg.to_string());
        self.fail_streak += 1;
        if permanent {
            self.retry_at = Some(Instant::now() + Duration::from_secs(60));
        } else if slow {
            self.retry_at = Some(Instant::now() + Duration::from_secs(5));
        } else {
            self.schedule_retry();
        }
        false
    }

    fn schedule_retry(&mut self) {
        let i = (BACKOFF.len() - 1).min(self.fail_streak.saturating_sub(1) as usize);
        self.retry_at = Some(Instant::now() + Duration::from_secs_f64(BACKOFF[i]));
    }

    /// `true` si alguna vez entrego un frame (diagnostico).
    #[allow(dead_code)]
    pub fn ever_ok(&self) -> bool {
        self.ever_ok
    }
}

impl Drop for Dxgi {
    fn drop(&mut self) {
        self.release();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Mapeo medido de StretchBlt COLORONCOLOR: centro de cada celda.
    #[test]
    fn indices_como_python() {
        // Python: ((2*arange(dh)+1)*sh)//(2*max(1,dh))
        let py = |sh: usize, dh: usize| -> Vec<usize> { (0..dh).map(|i| ((2 * i + 1) * sh) / (2 * dh.max(1))).collect() };
        for (sh, dh) in [(1826usize, 256usize), (867, 256), (28, 28), (100, 7), (3, 8), (1, 1)] {
            let v: Vec<usize> = (0..dh).map(|i| sample_index(i, sh, dh)).collect();
            assert_eq!(v, py(sh, dh));
            assert!(v.iter().all(|&x| x < sh.max(1)));
        }
        // Sin escalado: identidad
        assert!((0..28).all(|i| sample_index(i, 28, 28) == i));
    }
}
