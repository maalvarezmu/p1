const DEMO_USER_ID = 2; // hardcoded demo user

document.addEventListener("DOMContentLoaded", () => {
  const actions = document.querySelector(".payment-actions");
  const note = document.querySelector(".payment__note");
  if (!actions) return;

  const reservationId = actions.dataset.reservationId;
  const showtimeId = actions.dataset.showtimeId;
  const payBtn = actions.querySelector(".payment__pay");
  const failBtn = actions.querySelector(".payment__fail");

  payBtn.addEventListener("click", () => run("confirm", payBtn));
  failBtn.addEventListener("click", () => run("cancel", failBtn));

  async function run(action, clickedBtn) {
    setBusy(true, clickedBtn);
    hideNote();
    try {
      const resp = await fetch(`/api/reservations/${reservationId}/${action}`, {
        method: "POST",
        headers: { "X-User-Id": String(DEMO_USER_ID) },
      });

      if (resp.ok) {
        if (action === "confirm") {
          window.location.href = `/reservations/${reservationId}/success`;
        } else {
          // cancelled -> back to the seat map with a notice
          window.location.href = `/showtimes/${showtimeId}?cancelled=1`;
        }
        return;
      }

      const data = await resp.json().catch(() => ({}));
      const msg = typeof data.detail === "string" ? data.detail : `Error ${resp.status}`;
      showNote(msg);
    } catch (err) {
      showNote("Network error, please try again.");
    } finally {
      setBusy(false, clickedBtn);
    }
  }

  function setBusy(busy, clickedBtn) {
    payBtn.disabled = busy;
    failBtn.disabled = busy;
    if (busy) clickedBtn.dataset.prev = clickedBtn.textContent, (clickedBtn.textContent = "Processing…");
    else if (clickedBtn.dataset.prev) clickedBtn.textContent = clickedBtn.dataset.prev;
  }
  function showNote(msg) { if (note) { note.textContent = msg; note.hidden = false; } }
  function hideNote() { if (note) note.hidden = true; }
});
