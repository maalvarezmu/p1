// Step-3 action: turn the selection into a real hold, then move to payment.

const DEMO_USER_ID = 2; // hardcoded demo user

document.addEventListener("DOMContentLoaded", () => {
  const payBtn = document.querySelector(".summary__pay");
  const note = document.querySelector(".summary__note");
  if (!payBtn) return;

  const showtimeId = payBtn.dataset.showtimeId;
  const seatIds = payBtn.dataset.seatIds
    .split(",")
    .map((s) => Number(s))
    .filter((n) => Number.isInteger(n) && n > 0);

  payBtn.addEventListener("click", async () => {
    if (seatIds.length === 0) return;

    payBtn.disabled = true;
    const originalText = payBtn.textContent;
    payBtn.textContent = "Processing…";
    hideNote();

    try {
      const resp = await fetch(`/api/showtimes/${showtimeId}/reservations`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-User-Id": String(DEMO_USER_ID),
        },
        body: JSON.stringify({ seat_ids: seatIds }),
      });

      if (resp.status === 200) {
        const data = await resp.json();
        // hold created -> go to the payment screen for this reservation
        window.location.href = `/reservations/${data.id}/payment`;
        return;
      }

      if (resp.status === 409) {
        // some seats were taken meanwhile -> back to the map with a notice
        const data = await resp.json();
        const taken = (data.detail && data.detail.unavailable_seat_ids) || [];
        const qs = taken.length ? `?unavailable=${taken.join(",")}` : "";
        window.location.href = `/showtimes/${showtimeId}${qs}`;
        return;
      }

      // other errors: show inline, keep the selection
      const data = await resp.json().catch(() => ({}));
      showNote(data.detail ? JSON.stringify(data.detail) : `Error ${resp.status}`);
    } catch (err) {
      showNote("Network error, please try again.");
    } finally {
      payBtn.disabled = false;
      payBtn.textContent = originalText;
    }
  });

  function showNote(msg) {
    if (!note) return;
    note.textContent = msg;
    note.hidden = false;
  }
  function hideNote() {
    if (!note) return;
    note.hidden = true;
  }
});
