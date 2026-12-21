// Responsibility: THE SHAPE RAMP'S STOPS, in one place: the Viewer's heatmap (viewer.js ramp()) and every Compare tile
// coloured by a shape measure (workspace/compare/shape_ramp.js) read them from here, so the two can never drift.
// Boundaries: data only. Positions are fractions of the limit, in the ramp's flipped terms (0 = a perfect element,
// 1 = exactly at the limit); the ramp places SHAPE_PAST at its top end (the limit x 1.3, or the mesh's worst).

/* THE APPROVED RAMP (Areen, MOCKUPS APPROVED 21 Dec): amber up to the limit, red only past it. Dim stone for a perfect
   element, the wireframe stone through the calm range, warming to amber as it nears the limit (0.8, where the shape map
   always turned amber) and amber up to it, then a hard step to crimson the moment a value is past it, deepening to
   SHAPE_PAST at the top. No element inside the limit is ever red. */
export const SHAPE_STOPS = [[0, [110, 109, 101]], [0.5, [175, 174, 162]], [0.8, [236, 180, 92]], [1.0, [236, 180, 92]],
                            [1.0001, [226, 44, 44]]];
/** The deepest red, at the ramp's top end. */
export const SHAPE_PAST = [140, 14, 18];
