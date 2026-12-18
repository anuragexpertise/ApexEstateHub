/* Ledger Index tree: only the +/- chip expands or collapses a node.
   A click anywhere else on the row must not toggle the <details>; it falls through to Dash
   (list-row n_clicks), which opens the account's Ledger with its Account Profile below.
   Capture phase on document runs before React's handlers; the chip's click is stopped there so the
   row's own click handler does not also fire and navigate away. */
document.addEventListener("click", function (e) {
  var sum = e.target.closest && e.target.closest(".ledger-index-tree summary");
  if (!sum) return;
  if (e.target.closest(".li-caret")) {
    if (e.target.closest(".li-caret-leaf")) { e.preventDefault(); e.stopPropagation(); return; }
    e.stopPropagation();           // native <details> toggle still happens
  } else {
    e.preventDefault();            // no toggle; Dash opens the account
  }
}, true);
