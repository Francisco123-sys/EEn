(function () {
  const box = document.getElementById("qr");
  if (box && window.QRCode) new QRCode(box, { text: box.dataset.uri, width: 180, height: 180, correctLevel: QRCode.CorrectLevel.M });
})();
