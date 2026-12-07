# Collision-aware chase camera

Walk, bike and car share one continuous 0.25 m sphere cast from the current pivot toward the eye chosen by orbit, follow lag, terrain lift and car shake. The cast uses the collider list gathered from the loaded chunk grid for physics. It tests building walls, small props, parked cars, roof faces and rounded edges without allocating. The active car is excluded from the query.

The camera stops 4 cm before contact. Wall clearance takes priority when the boom has less than 0.6 m of room. The walking avatar hides at that distance, and the bike and rider hide at 1.0 m to allow for the bike's length. The car renderer already hides a vehicle when the near plane enters its bounds. Contraction is immediate. Recovery uses an 80 ms hold, an 8 cm deadband while obstructed, and a 0.30 s exponential time constant.

A point-clearance check on the same colliders bounds the near-plane corners. The projection keeps the normal 0.50 m near distance where clearance allows, with a 0.11 m floor for 16-bit depth. Chase mode uses a 2 cm CPU clipping pad so that the chunk renderer does not remove an extra metre of nearby walls. Walk and bike retain D-pad and L + stick orbit. In the car, L + stick orbits and the D-pad still steers.

## Verification

- `make -f Makefile.desktop test` passed with 39,412 main checks and 263 recent-module checks. New cases cover parallel corridor walls, an orbit toward a side wall, immediate contraction, avatar visibility, corner hysteresis, timed recovery, an arch opening, a 2 cm barrier, rounded pier and roof contacts, and initial overlap.
- `make -f Makefile.desktop autotest` passed. A separate headless input run loaded the synthetic campus and exercised walk, bike and car inputs with a Mercedes model copied into the generated fixture. It logged successful car entry and exit. Headless runs skip rendering.
- `make` produced `EBOOT.PBP`. The PSP SDK reported out-of-order import stubs. A separate build of the branch baseline reproduced the same warning.
- The camera step averaged 0.55 µs on the arm64 desktop over one million synthetic updates, with 384 candidates and orbit directions that crossed the corridor walls. PSP timing against the 0.1 ms budget and PSP rendering remain unverified.

The collider format stores footprint extrusions with roof tops. Mesh-only soffits are outside the sweep, and a pivot already embedded in a solid has no guaranteed clear near plane. The workspace lacked Stanford's streamed chunk pack, so the Main Quad examples were exercised through synthetic collider fixtures.

The changes are in the `codex/camera-passages` worktree. Git was denied permission to create the linked worktree's `index.lock`, and the escalation request failed. The local commit is pending.
