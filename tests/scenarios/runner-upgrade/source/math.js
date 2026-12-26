export function add(a, b) {
  return a + b
}

export function sign(n) {
  if (n > 0) {
    return 'pos'
  } else if (n < 0) {
    return 'neg'
  }
  return 'zero'
}

export const unused = () => {
  const x = 1
  return x
}
