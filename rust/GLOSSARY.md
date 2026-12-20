# Rust port: glossary

Each domain term of the original, its meaning, and its name in Rust. Add terms as units bring them.

| Term (Python) | Meaning | Rust name |
| --- | --- | --- |
| service layer | Everything in `src/meshpipeline` outside `cad/` and `engines/` | crate `hexera-app` (`rust/app`) |
| geometry core | `cad/` and `engines/`: OpenCascade, gmsh, VTK, Netgen code | stays Python; called through `geometry` client module |
| CRS | CAD repair service (`cad/repair_v4`, `cad/repair_v5`) | stays Python (ADR-001) |
