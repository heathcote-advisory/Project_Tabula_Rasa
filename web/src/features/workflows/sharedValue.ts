export function sharedValue<T>(values: T[], equal: (first: T, second: T) => boolean = Object.is) {
  return values.length && values.every(value => equal(value, values[0])) ? values[0] : undefined;
}
