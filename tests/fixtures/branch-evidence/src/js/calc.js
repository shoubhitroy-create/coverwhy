function classify(n) {
  if (n < 0) {
    return "neg";
  }
  return "pos";
}

function both(a) {
  let x;
  if (a) {
    x = 1;
  } else {
    x = 2;
  }
  return x;
}

function compound(a, b) {
  if (a && b) {
    return 1;
  }
  return 0;
}

module.exports = { classify, both, compound };
