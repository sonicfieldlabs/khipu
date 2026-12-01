export function requestSignal(signal?: AbortSignal, milliseconds = 60000) {
  const timeout = AbortSignal.timeout(milliseconds);
  return signal ? AbortSignal.any([signal, timeout]) : timeout;
}
