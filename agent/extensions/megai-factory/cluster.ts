import { randomUUID } from 'node:crypto';
import { FactoryError } from './board.ts';

// No configured coordinator means the usual single-host Factory behavior.
export async function clusterLock(project: string) {
  const address = process.env.MEGAI_FACTORY_CLUSTER_URL;
  const worker = process.env.MEGAI_FACTORY_CLUSTER_WORKER;
  const token = process.env.MEGAI_FACTORY_CLUSTER_TOKEN;
  if (address === undefined && worker === undefined && token === undefined) return;
  if (!address || !/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/.test(address) ||
      !worker || !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(worker) ||
      !token || !/^[a-f0-9]{64}$/.test(token)) {
    throw new FactoryError('Invalid Factory cluster settings. Use a loopback coordinator and provisioned worker credentials.');
  }
  const endpoint = new URL(`/locks/${project}`, address);
  const headers = {
    authorization: `Bearer ${token}`,
    'x-factory-worker': worker,
    'x-factory-claim': randomUUID(),
  };
  async function request(method: 'PUT' | 'DELETE') {
    // Replay the same claim after a dropped response. A second claim ID could
    // strand the first reservation after the server had already recorded it.
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const response = await fetch(endpoint, { method, headers, redirect: 'error', signal: AbortSignal.timeout(2500) });
        await response.body?.cancel();
        if (response.status < 500) return response.status;
      } catch {
        // The coordinator may have processed the request before the tunnel dropped.
      }
    }
  }
  const result = await request('PUT');
  if (result === 409) throw new FactoryError(`Another cluster run holds ${project}.`);
  if (result === 403) throw new FactoryError(`This cluster worker is not allowed to run ${project}.`);
  if (result !== 204) {
    // No task was started. It is safe to cancel this exact reservation.
    await request('DELETE');
    throw new FactoryError('Factory cluster coordinator unavailable. No task started.');
  }
  return async () => {
    if (await request('DELETE') !== 204) throw new FactoryError(`Cluster reservation for ${project} could not be released.`);
  };
}
