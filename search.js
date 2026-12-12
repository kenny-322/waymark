// Use the same spelling rules for cities, countries and places.
export function normalizeSearch(value) {
  return String(value || "").toLowerCase().replace(/ё/g, "е").replace(/й/g, "и")
    .normalize("NFD").replace(/\p{M}/gu, "")
    .replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

// Accept one insertion, deletion, substitution or adjacent transposition.
function oneEdit(a, b) {
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  while (i < a.length && a[i] === b[i]) i++;
  if (a.length > b.length) return a.slice(i + 1) === b.slice(i);
  if (a.length < b.length) return a.slice(i) === b.slice(i + 1);
  return a.slice(i + 1) === b.slice(i + 1) ||
    (a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2));
}

export function searchRank(query, fields) {
  if (!query) return Infinity;
  let best = Infinity;
  for (const value of fields) {
    if (!value) continue;
    if (value === query) return 0;
    if (value.startsWith(query)) best = Math.min(best, 1);
    else if (value.includes(" " + query)) best = Math.min(best, 2);
    else if (value.includes(query)) best = Math.min(best, 3);
    else if (best > 4 && query.length >= 4 &&
      (oneEdit(query, value) || value.split(" ").some(word => oneEdit(query, word)))) best = 4;
  }
  return best;
}
