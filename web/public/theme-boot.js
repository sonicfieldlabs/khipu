// Applies the stored theme before first paint (DESIGN.md §11): "light" or "dark";
// no stored value means System, which the tokens follow through prefers-color-scheme.
(function () {
  try {
    var theme = localStorage.getItem("khipu.theme");
    if (theme === "light" || theme === "dark")
      document.documentElement.setAttribute("data-theme", theme);
  } catch (error) {
    // Storage can be unavailable; System applies.
  }
})();
