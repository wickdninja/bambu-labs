# Engineering load-bearing prints (mounts, brackets, hooks)

Distilled from building a guitar wall mount four independent ways. When a print
holds something valuable off a wall, geometry is the easy part; the load path and
print orientation decide whether it holds or drops. This is the checklist.

## 1. Find the real load and moment

A wall-mounted hook is a cantilever. The killer is the bending moment, not the
weight.

- Electric guitar ≈ 3.5–4 kg. Acoustic ≈ 2–2.5 kg. Bass ≈ 4–5 kg.
- Moment arm = horizontal distance from the wall face to where the load hangs
  (the neck rest), typically 90–120 mm for a hand mount.
- Moment at the wall: `M = W · g · arm`. 4 kg × 9.81 × 0.11 m ≈ **4.3 N·m**.
  Apply a handling factor of ~2 (people bump guitars): design to ~8–9 N·m.

Use the toolkit to get the numbers instead of guessing:
- `mesh.mass(density)` — grams of solid plastic (PA6-GF ≈ 1.2, PETG ≈ 1.27).
- `mesh.center_of_mass()` — the true balance point (NOT `center()`, which is bbox).
- `mesh.section_area(axis, value)` — cross-section area at a plane, for section
  modulus `Z = b·h²/6` and bending stress `σ = M / Z`.

## 2. Layer orientation is the whole ballgame (FDM)

PA6-GF is ~110–140 MPa in-plane but FDM parts are far weaker **between layers**
(Z), often only 30–50% of that — and a peeling load on the layer lines is how
printed parts actually fail. So:

- **Orient every structural part so the tension from the bending moment runs
  ALONG the layers, never peeling them apart.** A wrist/arm should print lying on
  its side (long axis flat on the plate), not standing up.
- The four independent designs all landed at the same place: even on the weak Z
  axis the parts were 20–100× over-strength because the cross-sections are beefy.
  The strength margin is huge **if** you orient correctly. Orientation, not wall
  count, is the variable that matters.

## 3. Steel carries the load; plastic only locates

Never put printed plastic threads in sustained tension or bending — plastic
creeps under constant load and FDM threads strip. The load path must terminate in
metal:

- **Into the wall:** a lag screw / heavy wood screw into a **stud** or solid
  blocking. A 5/16" lag 2" into a stud ≈ 1300 N pull-out (SF ≈ 6 for our load).
  Bare-drywall toggles (~130–220 N) have essentially zero margin — stud or solid
  blocking only for a $1–2K guitar.
- **Plastic-to-metal joints:** use a **captured hex nut** (`fasteners.nut_pocket`)
  or a **brass heat-set insert** (`fasteners.heatset_boss`), so the bolt threads
  into steel/brass, not plastic. Transfer the overturning moment as **bearing on a
  keyed seat or counterbore**, not by bending the bolt.
- Add keyholes + countersunk screws (`fasteners.countersink`) for anti-rotation
  and peel resistance.

## 4. Material split

- **Structure** (wrist, bracket, base): PA6-GF (glass-fiber nylon). Stiff, strong,
  creep-resistant. Bone-toned (brown/white/yellow) — looks the part. Needs a
  **hardened nozzle** (0.6 mm tungsten carbide) and **drying** (80 °C, 8–12 h)
  right before printing; nylon is hygroscopic and wet nylon prints weak and stringy.
- **Neck cradle / contact liner**: soft and grippy so it won't mar a finish — TPU
  (95A) ideal; PETG-CF acceptable with a felt facing glued on. Cradle bearing
  stress is tiny (<0.05 MPa), so it's all about surface protection, not strength.
- **Facing**: adhesive felt on every face that touches the instrument or the wall.

## 5. A slicer recipe that holds

For the structural parts on a Bambu X1C with the 0.6 mm tungsten nozzle:

- Material: PA6-GF, dried. Nozzle 0.6 mm hardened. ~270–290 °C, bed/chamber per
  Bambu PA6-GF profile.
- Layer height 0.2–0.3 mm. **5–6 wall loops** (walls carry bending load far better
  than infill). **40–60% infill**, gyroid or grid. Solid top/bottom ≥5 layers.
- Orientation per part chosen for layer direction (section 2) — state it explicitly
  on every part.
- Optional: anneal PA6-GF to relieve stress and boost strength, accepting ~1–2%
  shrink (test fit first).
- Cradle in TPU: 0.4–0.6 mm nozzle ok (TPU isn't abrasive), 3–4 walls, 10–15% infill.

## 6. Before you ship the file

- `mesh.validate()` → `print_ready` True (no real open edges).
- Sanity-check σ = M/Z against the in-plane AND Z-adhesion strength; want SF ≥ 3
  on the weaker (Z) number after orientation.
- Confirm the steel fastener path is continuous from instrument load to wall stud.
- Render an assembly view (`render([part_a, part_b, ...])`) to verify fit before
  committing filament.
