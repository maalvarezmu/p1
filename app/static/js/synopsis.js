// Collapse long synopsis to a few lines and reveal a "See more" toggle
// only when the text actually overflows.
document.querySelectorAll("[data-expandable]").forEach((el) => {
    const btn = el.parentElement.querySelector(".see-more");
    if (!btn) return;

    // show the button only if the text is taller than its clamped height
    if (el.scrollHeight > el.clientHeight + 2) {
        btn.hidden = false;
    }

    btn.addEventListener("click", () => {
        const expanded = el.classList.toggle("synopsis--expanded");
        btn.textContent = expanded ? "See less" : "See more";
    });
});
