/** Protocol B: HTTP POST sending and SSE receiving. */

class SSETransport {
  constructor() {
    this.source = null;
  }

  connect({
    token,
    username,
    lastSeq,
    storeId,
    onSession,
    onMessage,
    onReady,
    onError
  }) {
    this.close();

    const params = new URLSearchParams();

    if (token) {
      params.set('token', token);
    } else {
      params.set('user', username);
    }

    params.set('last_seq', String(lastSeq || 0));

    if (storeId) {
      params.set('store_id', storeId);
    }

    const source = new EventSource(
      `/api/stream?${params.toString()}`
    );

    this.source = source;

    source.addEventListener('session', (event) => {
      if (source !== this.source) return;
      onSession(JSON.parse(event.data));
    });

    source.onmessage = (event) => {
      if (source !== this.source) return;
      onMessage(JSON.parse(event.data));
    };

    source.addEventListener('ready', () => {
      if (source !== this.source) return;
      onReady();
    });

    source.onerror = () => {
      if (source !== this.source) return;
      onError(source.readyState === EventSource.CLOSED);
    };
  }

  async send(frame, token, username) {
    const payload = {
      id: frame.id,
      to: frame.to,
      body: frame.body,
      ...(token ? { token } : { from: username })
    };

    const response = await fetch('/api/messages', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(10000)
    });

    if (!response.ok) {
      const data = await response.json().catch(() => ({}));

      const error = new Error(
        data.detail || `HTTP error ${response.status}`
      );

      error.status = response.status;
      throw error;
    }

    return await response.json();
  }

  close() {
    if (this.source) {
      this.source.close();
      this.source = null;
    }
  }
}