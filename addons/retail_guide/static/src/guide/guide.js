/* The handbook's search box. Plain script, not an asset bundle entry: the page is rendered by a
   controller outside the web client and loads this file directly. */
(function () {
    var q = document.getElementById("rc-q");
    var nohits = document.getElementById("rc-nohits");
    var bar = document.getElementById("rc-search");
    var sections = [].slice.call(document.querySelectorAll(".rc-main section"));
    var railLinks = [].slice.call(document.querySelectorAll(".rc-rail a"));

    // Arabic is typed as it is pronounced, not as the page spells it: somebody looking for
    // "إجازة" types "اجازه". Harakat, the three alifs, the two yaas and the taa marbuta are
    // folded away on both sides so that spelling stops mattering.
    function norm(s) {
        return (s || "").toLowerCase()
            .replace(/[ـً-ْ]/g, "")
            .replace(/[أإآ]/g, "ا")
            .replace(/ى/g, "ي")
            .replace(/ة/g, "ه");
    }

    sections.forEach(function (s) {
        s.dataset.hay = norm(s.textContent);
    });

    function filter() {
        var term = norm(q.value.trim());
        var hits = 0;
        sections.forEach(function (s) {
            var show = !term || s.dataset.hay.indexOf(term) !== -1;
            s.hidden = !show;
            if (show) {
                hits++;
            }
        });
        // A rail entry pointing at a hidden section would scroll nowhere.
        railLinks.forEach(function (a) {
            var target = document.querySelector(a.getAttribute("href"));
            a.hidden = !!(target && target.hidden);
        });
        nohits.style.display = hits ? "none" : "block";
    }

    q.addEventListener("input", filter);

    // position:sticky gives no event of its own, so the border under the search box is driven by
    // an empty element just above it leaving the viewport.
    var sentinel = document.createElement("div");
    bar.parentNode.insertBefore(sentinel, bar);
    if ("IntersectionObserver" in window) {
        new IntersectionObserver(function (entries) {
            bar.classList.toggle("rc-stuck", !entries[0].isIntersecting);
        }).observe(sentinel);
    }
})();
