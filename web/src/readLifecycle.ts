/** Shared arithmetic/errors; each reader owns cancellation and its disclosure lease. */
export const backoffDelay = (
  interval: number,
  failures: number,
  ceiling = 60000,
) => Math.min(interval * 2 ** failures, ceiling);
export const readError = (value: unknown, fallback: string): Error =>
  value instanceof Error ? value : new Error(fallback);
export const errorMessage = (value: unknown, fallback: string): string =>
  readError(value, fallback).message;
