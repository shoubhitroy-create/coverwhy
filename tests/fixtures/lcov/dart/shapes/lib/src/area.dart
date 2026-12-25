int area(int w, int h) {
  if (w < 0 || h < 0) {
    throw ArgumentError('negative');
  }
  var total = 0;
  for (var i = 0; i < h; i++) {
    total += w;
  }
  return total;
}
