import 'src/area.dart';
export 'src/area.dart';

/// Classifies a rectangle.
String classify(int w, int h) {
  if (w == h) {
    return 'square';
  }
  return w > h ? 'wide' : 'tall';
}

int unusedHelper(int x) {
  final y = x * 2;
  return y + 1;
}

class Box {
  Box(this.w, this.h);
  final int w;
  final int h;

  int get size => area(w, h);

  Box operator +(Box other) => Box(w + other.w, h + other.h);

  @override
  String toString() => 'Box($w, $h)';
}
