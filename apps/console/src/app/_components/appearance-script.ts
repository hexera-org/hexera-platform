// Responsibility: The inline script that wears the saved Settings - Dark or Light, the colour set - on <html>
// before the first paint, so a light console never flashes dark.
// Boundaries: pure text, the same line public/static/index.html (the /ui shell the API serves) carries; public/static/js/shell/appearance.js owns the menu and the two keys.

export const APPEARANCE_SCRIPT =
  'try{var d=document.documentElement,s=localStorage,v;d.dataset.theme=s.getItem("hexera.theme")==="light"?"light":"dark";v=s.getItem("hexera.viewport");d.dataset.viewport=/^(cae|softblue|charcoal|neutral|studio|teal|blueprint|slate)$/.test(v)?v:"charcoal"}catch(e){}';
