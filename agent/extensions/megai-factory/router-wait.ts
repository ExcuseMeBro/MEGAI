// megai-model-router reservation: wait for its switch to land, but give up at once on /factory stop.
export function untilSettledOrAborted(promise: Promise<unknown>, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    if (signal.aborted) { reject(signal.reason ?? new Error('aborted')); return; }
    const onAbort = () => reject(signal.reason ?? new Error('aborted'));
    signal.addEventListener('abort', onAbort, { once: true });
    promise.then(() => resolve(), () => resolve()).finally(() => signal.removeEventListener('abort', onAbort));
  });
}
