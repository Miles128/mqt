/** 统一 HTTP 客户端：超时、错误归一化。 */

const DEFAULT_TIMEOUT_MS = 20_000;

/** 长任务（回测/全市场扫描）使用的超时。 */
export const LONG_TIMEOUT_MS = 180_000;

function withTimeout(init: RequestInit | undefined, timeoutMs: number): RequestInit {
  const timeout = AbortSignal.timeout(timeoutMs);
  const caller = init?.signal;
  return {
    ...init,
    signal: caller ? AbortSignal.any([timeout, caller]) : timeout,
  };
}

export async function request<T>(
  url: string,
  init?: RequestInit,
  timeoutMs: number = DEFAULT_TIMEOUT_MS,
): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(url, withTimeout(init, timeoutMs));
  } catch (error) {
    const name = (error as DOMException | undefined)?.name;
    if (name === "TimeoutError") {
      throw new Error(`请求超时（${Math.round(timeoutMs / 1000)} 秒）：${url}`);
    }
    throw error;
  }
  if (!resp.ok) {
    const detail = await resp.json().catch(() => ({}));
    throw new Error((detail as { detail?: string }).detail ?? `HTTP ${resp.status}`);
  }
  if (resp.status === 204) return undefined as T;
  return resp.json() as Promise<T>;
}

export function jsonInit(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}

/** 长耗时只读接口（全市场扫描/板块刷新）。 */
export function longRequest<T>(url: string, init?: RequestInit): Promise<T> {
  return request<T>(url, init, LONG_TIMEOUT_MS);
}
