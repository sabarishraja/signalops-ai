document.documentElement.classList.add('js');  // The run section gets room to scroll only when something will move.
// The dashboard used to live at "/". Send old deep links such as /#campaigns to /app with the same hash.
if (/^#(overview|company|campaigns|accounts|account|signals|outreach|activity|settings)\b/.test(location.hash)) {
  location.replace('/app' + location.hash);
}
