// What a run is called in a list. Pure, so it is testable without rendering the list.

/** What a run is called in a list.
 *
 * A dispute creates a FRESH job and links no conversation to it, so the label the run list joins
 * through `ChatSession` is null for every re-review. Falling through to "Untitled study" made
 * them all identical and made a deliberate re-run look like a nameless one. The API says which
 * is which via `is_rerun`; this says it in words.
 */
export function runTitle(run: {
  task_label: string | null;
  is_rerun?: boolean;
  geometry_filename?: string | null;
}): string {
  // THE FILE IS THE NAME (P-02, P-33): two runs of the same task read alike, the file they mesh does not
  const file = run.geometry_filename?.trim();
  if (file) {
    return run.is_rerun ? `Re-review of ${file}` : file;
  }
  if (run.task_label) {
    return run.task_label;
  }
  return run.is_rerun ? "Re-review of an earlier run" : "Untitled run";
}
