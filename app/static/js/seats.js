// Seat selection for the step-2 map. Selection state lives in the DOM

const DEMO_USER_ID = 2; // hardcoded demo user 

document.addEventListener("DOMContentLoaded", () => {
  const grid = document.querySelector(".seat-grid");
  const bar = document.querySelector(".selection-bar");
  if (!grid || !bar) return;

  const showtimeId = grid.dataset.showtimeId;
  const countEl = bar.querySelector(".selection-bar__count");
  const totalEl = bar.querySelector(".selection-bar__total");
  const continueBtn = bar.querySelector(".selection-bar__continue");

  grid.addEventListener("click", (event) => {
    const seat = event.target.closest(".seat");
    if (!seat || seat.disabled || seat.classList.contains("seat--taken")) return;
    seat.classList.toggle("seat--selected");
    refresh();
  });

  function selectedSeats() {
    return Array.from(grid.querySelectorAll(".seat.seat--selected"));
  }

  function refresh() {
    const seats = selectedSeats();
    const total = seats.reduce((sum, s) => sum + Number(s.dataset.price), 0);
    countEl.textContent = seats.length;
    totalEl.textContent = total.toLocaleString("es-CO");
    continueBtn.disabled = seats.length === 0;
  }

  continueBtn.addEventListener("click", () => {
    const ids = selectedSeats().map((s) => s.dataset.seatId);
    if (ids.length === 0) return;
    window.location.href = `/showtimes/${showtimeId}/summary?seats=${ids.join(",")}`;
  });

  refresh(); // initialize (0 selected)
});
