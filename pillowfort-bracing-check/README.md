# Pillowfort bracing check

The 50 × 3.7 mm PVC-U frame becomes much stiffer across the entrance when the side cables engage. This shifts load into the cable terminations and their foot assemblies. In the braced cases, the highest calculated pipe stress occurs halfway up the right entrance post. The strongest uplift demand occurs at one of the feet shared by two braced bays, depending on the direction of the rear push.

## Entrance movement

These are peak movements at the reported model nodes with a single 100 N push across the centre of the entrance header. The cases below leave out gravity for comparison. All foot positions are held, and the feet can rotate.

| Cable condition | Rigid hubs | Illustrative flexible hubs |
|---|---:|---:|
| No cables | 51.1 mm | — |
| Snug cables | 2.4 mm | 2.8 mm |
| 2 mm of axial take-up in each cable | 8.2 mm | 15.8 mm |

With the rigid hubs and the feet restrained against rotation as well as translation, the corresponding results are 15.2, 1.8 and 5.3 mm. The flexible-hub unbraced cases in the raw data exhibit very large displacement. They flag sensitivity to loss of bracing and fall outside the useful range of the small-displacement calculation.

## Where to look first

| Area | Demand in the flexible-hub checks with PVC self-weight |
|---|---|
| Midpoint of the right entrance post | A 100 N push across the opening on the post itself gives 6.86 MPa peak nominal normal stress and 22.1 mm peak movement with 2 mm of cable take-up. The calculated stress combines axial and bending effects in the intact pipe section. |
| Shared feet at the junctions of two braced bays | A 100 N sideways push on the centre rear eave produces approximately 325 N of uplift demand at foot 3 with snug cables. The highest cable tension is about 215 N, and the two cables at that foot produce about 319 N of combined pull. Reversing the push produces similar demand at foot 8. |
| Upper cable terminations and printed sockets | The rear push also puts tension into the upper attachments. Connection capacity depends on the actual termination, hub, pipe engagement and load eccentricity. Review these connections together with the feet and wood-ring restraint. |

These values are screening demands for the modeled loads. Failure load, first component to break, and suitability for occupancy remain unverified. Have a structural engineer review the as-built joints, cable terminations, foot assemblies, timber ring and restraint at the venue before anyone enters the pod.

## Geometry and assumptions

- Source model `281126_PILLOWFORT_Size_Variation.3dm`, compact variant, `Pod - MultiPipe centrelines` layer. `geometry.json` retains the 25 Rhino joint coordinates and source object IDs. The 48 centreline members total 41.942 m and preserve the roof. The selected east entrance is the unpaneled bay with an eave approximately 1.564 m above its feet.
- Bay 1 is the entrance. Bays 2, 3, 7 and 8 receive crossed cables, leaving projection bays 4–6 clear. Post 1 is on the left of the entrance as you look in, and post 2 is on the right. Model X is across the entrance, Y points into the pod and Z points up.
- The pipes are elastic beam elements with 50 mm outside diameter, 3.7 mm walls, representative short-term PVC modulus of 3,000 MPa, Poisson ratio 0.38 and density 1.4 g/cm³. The earlier 3 mm wall assumption was also run as a separate unbraced reference. Loads act at member midpoints where applicable. [Rigid PVC reference properties](https://www.westlakepipe.com/sites/default/files/PI-TB-010-US-EN-0223.1_PVC-Pipe-Eng-Props.pdf)
- Cables carry tension only and cross without joining. The assumed axial stiffness uses a nominal 3 mm 7×7 rope as an example. Both the snug and 2 mm take-up cases use zero initial pretension. Actual cable and termination stiffness, sag and installation tension remain to be measured. [Wire rope stiffness reference](https://www.s3i.co.uk/wire-rope-technical.php)
- The rigid-hub and flexible-hub cases test the effect of rotation at connections. The flexible case uses an illustrative 120 N·m/rad spring for each beam-end rotation at the above-base joints. Printed-hub stiffness remains unmeasured. All cases hold the foot positions, so sliding and pull-out require separate checks. Brace loads act at joint centres. The weight cases include only the PVC. Panels, cable hardware, lights, possible impact, second-order buckling, creep and local connection failure require separate checks.
- Separate 100 N test loads were applied in both horizontal directions and both senses at the entrance rail, right entrance post, rear rail and crown, plus a downward entrance-rail load. These are diagnostic loads. Allowable visitor load remains unverified.

## Reproduce the calculation

From this folder, run `python run_screen.py geometry.json --entrance 3` with NumPy, then `python plot_hotspots.py` with NumPy and Matplotlib. The solver writes `cases.csv` and `results.json`. Negative vertical foot reactions in the JSON represent hold-down force required from the modeled restraint. The scripts leave the Rhino input untouched.

The calculation was checked against analytic cantilever bending and a one-cable engagement example. All 289 scenario/load combinations passed global force and moment equilibrium checks. The braced cases also passed the cable-engagement checks.
