import 'package:shapes/shapes.dart';
import 'package:shapes/src/never.dart' as never;

void main(List<String> args) {
  if (args.contains('b')) {
    if (classify(1, 2) != 'tall') throw StateError('classify');
    if ((Box(1, 2) + Box(3, 4)).w != 4) throw StateError('plus');
  } else {
    if (classify(3, 3) != 'square') throw StateError('classify');
    if (Box(2, 3).size != 6) throw StateError('size');
  }
  if (args.contains('never')) never.neverCalled(1);
}
