import type { ResearchEvent, SSEEvent } from '../types';
import { getBase, authHeaders } from './api';
import { timeZoneHeaders } from './timezone';

export interface ChatRequest {
  model: string;
  messages: Array<{ role: string; content: string | Array<{ type: 'text'; text: string } | { type: 'image_url'; image_url: { url: string } }> }>;
  stream: true;
  temperature?: number;
  max_tokens?: number;
}

export async function* streamChat(
  request: ChatRequest,
  signal?: AbortSignal,
): AsyncGenerator<SSEEvent> {
  const base = getBase();
  const maxAttempts = 2;

  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    if (signal?.aborted) throw new DOMException('The operation was aborted', 'AbortError');

    let response: Response;
    try {
      response = await fetch(`${base}/v1/chat/completions`, {
        method: 'POST',
        headers: authHeaders({ 'Content-Type': 'application/json', ...timeZoneHeaders() }),
        body: JSON.stringify(request),
        signal,
      });
    } catch (error) {
      if (signal?.aborted || attempt === maxAttempts) throw error;
      await new Promise((resolve) => window.setTimeout(resolve, 400));
      continue;
    }

    if (!response.ok) {
      const detail = await response.text().catch(() => '');
      const error = new Error(detail || `Chat request failed: ${response.status}`);
      if (![408, 429, 500, 502, 503, 504].includes(response.status) || attempt === maxAttempts) {
        throw error;
      }
      await new Promise((resolve) => window.setTimeout(resolve, 400 * attempt));
      continue;
    }
    if (!response.body) {
      if (attempt === maxAttempts) throw new Error('AI応答ストリームが空でした。');
      await new Promise((resolve) => window.setTimeout(resolve, 400));
      continue;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let currentEvent: string | undefined;
    let dataLines: string[] = [];
    let receivedText = false;
    let receivedToolCall = false;
    let receivedError = false;
    let streamDone = false;

    const dispatchFrame = (): SSEEvent | null => {
      if (dataLines.length === 0) {
        currentEvent = undefined;
        return null;
      }
      const data = dataLines.join('\\n');
      const event = currentEvent;
      dataLines = [];
      currentEvent = undefined;
      if (data === '[DONE]') {
        streamDone = true;
        return null;
      }
      if (event === 'error') receivedError = true;
      try {
        const parsed = JSON.parse(data);
        if (typeof parsed?.choices?.[0]?.delta?.content === 'string' && parsed.choices[0].delta.content.length > 0) {
          receivedText = true;
        }
      } catch {
        if (event === 'error') receivedError = true;
      }
      if (event === 'tool_call_start') receivedToolCall = true;
      return { event, data };
    };

    try {
      while (!streamDone) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        // Normalize CRLF and parse complete SSE lines without dropping a
        // final event when Safari splits a network chunk at an arbitrary byte.
        const lines = buffer.split(/\\r?\\n/);
        buffer = lines.pop() ?? '';
        for (const line of lines) {
          if (line === '') {
            const event = dispatchFrame();
            if (event) yield event;
            if (streamDone) break;
          } else if (line.startsWith(':')) {
            // SSE comment / keep-alive.
          } else if (line.startsWith('event:')) {
            currentEvent = line.slice(6).trim();
          } else if (line.startsWith('data:')) {
            dataLines.push(line.slice(5).replace(/^ /, ''));
          }
        }
      }

      buffer += decoder.decode();
      if (buffer) {
        const finalLines = buffer.split(/\\r?\\n/);
        for (const line of finalLines) {
          if (line.startsWith('event:')) currentEvent = line.slice(6).trim();
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
        }
      }
      const finalEvent = dispatchFrame();
      if (finalEvent) yield finalEvent;
    } finally {
      reader.releaseLock();
    }

    if (receivedText || receivedToolCall || receivedError || signal?.aborted) return;
    if (attempt === maxAttempts) {
      throw new Error('AIから空の応答が返されました。接続先モデルが一時的に応答できなかった可能性があります。もう一度お試しください。');
    }
    // Retry only a truly empty stream. Never replay a turn that already
    // started a tool call, to avoid executing the same action twice.
    await new Promise((resolve) => window.setTimeout(resolve, 500));
  }
}

export async function* streamResearch(
  query: string,
  model?: string,
  signal?: AbortSignal,
): AsyncGenerator<ResearchEvent> {
  // /api/research is mounted at the server root — strip any trailing /v1
  // from the base so configurations like "http://host:8000/v1" still resolve.
  const base = getBase().replace(/\/v1\/?$/, '');
  const response = await fetch(`${base}/api/research`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ query, ...(model ? { model } : {}) }),
    signal,
  });

  if (!response.ok) {
    throw new Error(`Research request failed: ${response.status}`);
  }

  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        const data = line.slice(6);
        if (data === '[DONE]') return;
        try {
          const parsed = JSON.parse(data) as ResearchEvent;
          yield parsed;
          if (parsed.type === 'done') return;
        } catch {
          // skip malformed chunks
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}
