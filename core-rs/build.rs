//! Windows: incrusta icono e informacion de version para que el Administrador
//! de tareas muestre el motor como "Ambilight Control" (mismo nombre que la UI,
//! para que se agrupen) con el icono de
//! la app (sin esto aparece solo como "core-ambilight.exe").

fn main() {
    const ICON: &str = "../codigo-fuente/assets/icon.ico";
    println!("cargo:rerun-if-changed={ICON}");
    println!("cargo:rerun-if-changed=build.rs");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        let mut res = winresource::WindowsResource::new();
        res.set_icon(ICON)
            .set("FileDescription", "Ambilight Control")
            .set("ProductName", "Ambilight Control")
            .set("CompanyName", "Ambilight Control")
            .set("InternalName", "core-ambilight")
            .set("OriginalFilename", "core-ambilight.exe");
        if let Err(e) = res.compile() {
            println!("cargo:warning=no se pudieron incrustar los recursos de Windows: {e}");
        }
    }
}
