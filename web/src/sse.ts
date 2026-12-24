export type Ev = { kind: string; data: any };

/** 받은 청크를 이어 붙여 이벤트로 나눈다. 청크는 이벤트 중간에서도 끊겨 온다 */
export function splitter(on: (e: Ev) => void) {
  let rest = "";
  return (chunk: string) => {
    rest += chunk;
    for (;;) {
      const end = /\r\n\r\n|\n\n|\r\r/.exec(rest);
      if (!end) return;
      const block = rest.slice(0, end.index);
      rest = rest.slice(end.index + end[0].length);
      let kind = "message";
      const data: string[] = [];
      for (const line of block.split(/\r\n|\n|\r/)) {
        if (line.startsWith("event:")) kind = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
      }
      if (data.length) on({ kind, data: JSON.parse(data.join("\n")) });
    }
  };
}

export async function why(r: Response): Promise<string> {
  try {
    const d = (await r.json()).detail;
    return typeof d === "string" ? d : "입력 형식이 올바르지 않습니다";
  } catch {
    return `서버가 ${r.status} 오류를 반환했습니다`;
  }
}

/** EventSource는 GET만 지원하므로 fetch로 받는다 */
export async function stream(url: string, init: { body?: unknown; token?: string; signal?: AbortSignal }, on: (e: Ev) => void) {
  const r = await fetch(url, {
    method: "POST",
    signal: init.signal,
    headers: { "content-type": "application/json", ...(init.token ? { authorization: `Bearer ${init.token}` } : {}) },
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  if (!r.ok || !r.body) throw new Error(await why(r));
  const feed = splitter(on);
  const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    feed(value);
  }
}
