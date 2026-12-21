// Responsibility: A running study's Stop beside the chat box (spec F2), shown only while a study runs and Opus has no
// turn going: while Opus answers, the composer's own Send is Stop (shell/composer.js syncSend), and a message sent then
// waits its turn on the server (DESIGN "Console", 20 Dec). Also labels the next message with what it was about.
// Boundaries: it talks to the chat only through the registry's `chat` (turnRunning, onTurnState, interceptSend,
// controlsHost) and to a study through api/workspace.js; it draws only its one button.

/* deps: {chat, stopStudy(sid, id), currentPart(), getContext(), labelNext(context) -> marks the next user bubble drawn
          with what it was about} */
export function mountControls(deps) {
  const { chat } = deps;
  const host = chat.controlsHost && chat.controlsHost();
  if (!host) return null;
  const box = document.createElement("div");
  box.innerHTML = `<button type="button" class="wsx-ctl wsx-ctl-btn wsx-stop" data-ctl="stop" hidden aria-label="Stop the study">`
    + `<span>Stop</span></button>`;
  const stopBtn = box.querySelector('[data-ctl="stop"]');
  host.append(stopBtn);
  let study = null;          // the study running now ({id})
  let stopping = false;
  const running = () => Boolean(chat.turnRunning && chat.turnRunning());

  function sync() {
    stopBtn.hidden = !(study && !running());
    stopBtn.disabled = stopping;
    stopBtn.querySelector("span").textContent = stopping ? "Stopping…" : "Stop";
    stopBtn.classList.toggle("wsx-on", !stopBtn.hidden);
  }

  // every message goes at once (the server keeps the order); it is labelled with what it was about
  chat.interceptSend(() => {
    if (deps.labelNext) deps.labelNext(deps.getContext ? deps.getContext() : {});
    return false;
  });
  chat.onTurnState(() => sync());

  stopBtn.addEventListener("click", async () => {
    if (stopping || !study || !deps.stopStudy) return;
    const part = deps.currentPart ? deps.currentPart() : {};
    stopping = true; sync();
    try { await deps.stopStudy(part.sid, study.id); } catch { /* the study push says how it stands */ }
    stopping = false;
    sync();
  });

  sync();
  return {
    el: host,
    sync,
    setStudy(s) { study = s && s.status === "running" ? { id: s.id } : (study && s && s.id !== study.id ? study : null); sync(); },
  };
}
