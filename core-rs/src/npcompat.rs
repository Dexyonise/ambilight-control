//! Reproduccion exacta del orden de operaciones en coma flotante de numpy
//! (2.x, Windows, OpenBLAS Haswell) para que Rust de los mismos bytes que
//! `core/capture.py`. Cada funcion cita la operacion numpy que imita; las
//! pruebas de equivalencia (`extract.rs`, `blackbars.rs`) las validan contra
//! fixtures generados con el Python real.

/// `np.add.reduce` sobre `a` contiguo (eje contiguo / `x.sum()` de un array
/// C-contiguo): suma por parejas de numpy (`pairwise_sum`), bloques de 8.
pub fn pairwise(a: &[f64]) -> f64 {
    let n = a.len();
    if n < 8 {
        let mut res = 0.0;
        for &x in a {
            res += x;
        }
        res
    } else if n <= 128 {
        let mut r = [a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]];
        let lim = n - (n % 8);
        let mut i = 8;
        while i < lim {
            for (j, rj) in r.iter_mut().enumerate() {
                *rj += a[i + j];
            }
            i += 8;
        }
        let mut res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        while i < n {
            res += a[i];
            i += 1;
        }
        res
    } else {
        let mut n2 = n / 2;
        n2 -= n2 % 8;
        pairwise(&a[..n2]) + pairwise(&a[n2..])
    }
}

/// `cblas_ddot` de OpenBLAS con el nucleo Haswell (AVX2+FMA), que es el que
/// usa `np.convolve`: bloques de 16 con 4 acumuladores de 4 carriles (FMA),
/// reduccion horizontal fija y cola escalar sin FMA.
pub fn ddot_haswell(x: &[f64], y: &[f64]) -> f64 {
    let n = x.len().min(y.len());
    let n1 = n & !15;
    let mut dot = 0.0f64;
    let mut i = 0;
    if n1 > 0 {
        let mut acc = [[0.0f64; 4]; 4];
        while i < n1 {
            for (r, row) in acc.iter_mut().enumerate() {
                for (l, v) in row.iter_mut().enumerate() {
                    *v = x[i + 4 * r + l].mul_add(y[i + 4 * r + l], *v);
                }
            }
            i += 16;
        }
        // vextractf128 + vaddpd: (l0+l2, l1+l3) por registro
        let xm: [[f64; 2]; 4] = [
            [acc[0][0] + acc[0][2], acc[0][1] + acc[0][3]],
            [acc[1][0] + acc[1][2], acc[1][1] + acc[1][3]],
            [acc[2][0] + acc[2][2], acc[2][1] + acc[2][3]],
            [acc[3][0] + acc[3][2], acc[3][1] + acc[3][3]],
        ];
        let s45 = [xm[0][0] + xm[1][0], xm[0][1] + xm[1][1]];
        let s67 = [xm[2][0] + xm[3][0], xm[2][1] + xm[3][1]];
        let t = [s45[0] + s67[0], s45[1] + s67[1]];
        dot = t[0] + t[1];
    }
    while i < n {
        dot += y[i] * x[i];
        i += 1;
    }
    dot
}

/// `round()` de Python (mitad al par) a entero.
pub fn round_half_even(x: f64) -> i64 {
    x.round_ties_even() as i64
}

/// `np.percentile(row, q_pct, method="linear")` de una fila (se ordena una
/// copia en `scratch`). Misma formula que numpy (`_lerp` incluido).
pub fn percentile_linear(row: &[f64], q_pct: f64, scratch: &mut Vec<f64>) -> f64 {
    let n = row.len();
    if n == 0 {
        return f64::NAN;
    }
    scratch.clear();
    scratch.extend_from_slice(row);
    scratch.sort_by(|a, b| a.total_cmp(b));
    let q = q_pct / 100.0;
    let virt = (n as f64 - 1.0) * q;
    let (prev, next, gamma);
    if virt >= n as f64 - 1.0 {
        prev = n - 1;
        next = n - 1;
        gamma = virt - prev as f64;
    } else if virt <= 0.0 {
        prev = 0;
        next = 0;
        gamma = virt;
    } else {
        prev = virt.floor() as usize;
        next = prev + 1;
        gamma = virt - prev as f64;
    }
    let a = scratch[prev];
    let b = scratch[next];
    let diff = b - a;
    if gamma >= 0.5 { b - diff * (1.0 - gamma) } else { a + diff * gamma }
}
