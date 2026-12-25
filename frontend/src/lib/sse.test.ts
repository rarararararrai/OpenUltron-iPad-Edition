import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ChatRequest } from './sse';

const request: ChatRequest = {
  model: 'qwen/qwen4-35b-a3b',
  messages: [{ role: 'user', content: 'Hello' }],
  stream: true,
};

function responseFromChunks(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(body, {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('streamChat SSE framing', () => {
  it('parses CRLF frames split across arbitrary network chunks', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        responseFromChunks([
          'data: {"choices":[{"delta":{"content":"Hello"}}]}\r',
          '\n\r',
          '\ndata: [DONE]\r\n\r\n',
        ]),
      ),
    );

    const { streamChat } = await import('./sse');
    const events = [];
    for await (const event of streamChat(request)) events.push(event);

    expect(events).toHaveLength(1);
    expect(JSON.parse(events[0].data).choices[0].delta.content).toBe('Hello');
  });

  it('dispatches the final data frame when the stream closes without a blank line', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        responseFromChunks([
          'data: {"choices":[{"delta":{"content":"Final chunk"}}]}',
        ]),
      ),
    );

    const { streamChat } = await import('./sse');
    const events = [];
    for await (const event of streamChat(request)) events.push(event);

    expect(events).toHaveLength(1);
    expect(JSON.parse(events[0].data).choices[0].delta.content).toBe('Final chunk');
  });
});
