# Port rules

Behavior the port must keep exactly, learned from corrections. Every agent prompt rust-anything writes includes these rules. Edit them by hand, or add one with `rust-anything rules --add`.

- face_at/face_among: Python's reference is recorded with OPENBLAS_CORETYPE pinned to Haswell; the port reproduces that kernel's ddot/dgemv summation order (mul_add where the kernel fuses) bit-exact
