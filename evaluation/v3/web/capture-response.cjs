// 브라우저의 원래 응답 스트림은 화면에 돌려주고, 복제본만 즉시 파일로 보존한다.
const fs = require('node:fs');

async function installTurnCapture(page) {
  let pending = null;
  await page.exposeBinding('__saveEvaluationResponse', async (_, record) => {
    const slot = pending;
    if (!slot) return;
    pending = null;
    clearTimeout(slot.timer);
    try {
      if (record.request?.text !== slot.question) throw Error('Captured request mismatch');
      if (record.error) throw Error(record.error);
      // DOM·스크린샷·SSE 해석 실패가 있어도 원본 응답을 먼저 남긴다. 기존 파일은 덮어쓰지 않는다.
      fs.writeFileSync(slot.outputBase + '.sse', record.raw, {flag: 'wx'});
      fs.writeFileSync(slot.outputBase + '.response.json', JSON.stringify({
        status: record.status, request: record.request, captured_at: record.captured_at,
        timings: record.timings,
      }, null, 2), {flag: 'wx'});
      slot.resolve(record);
    } catch (error) {
      slot.reject(error);
    }
  });
  await page.addInitScript(() => {
    const originalFetch = window.fetch;
    window.fetch = async function (input, init) {
      const started = performance.now();
      const url = typeof input === 'string' ? input : input.url;
      const method = init?.method || input?.method || 'GET';
      // 평가 브라우저만 기존 서버 계측을 요청한다. 일반 상담 화면에서는 보내지 않는다.
      if (new URL(url, location.href).pathname === '/api/ai/turns' && method.toUpperCase() === 'POST') {
        const headers = new Headers(init?.headers || input?.headers);
        headers.set('x-local-ai-analysis', '1');
        init = {...init, headers};
      }
      const response = await originalFetch.call(this, input, init);
      if (new URL(url, location.href).pathname === '/api/ai/turns' && method.toUpperCase() === 'POST') {
        let request;
        try { request = JSON.parse(init.body); } catch { request = null; }
        // CDP의 늦은 getResponseBody 조회에 의존하지 않는다. 원래 fetch의 인자·응답은 유지한다.
        (async () => {
          const reader = response.clone().body.getReader();
          const decoder = new TextDecoder();
          let raw = '', pending = '';
          const timings = {first_sse_ms: null, first_answer_ms: null, response_ms: null};
          const receive = text => {
            raw += text;
            pending += text;
            let boundary;
            while ((boundary = /\r?\n\r?\n/.exec(pending))) {
              const event = pending.slice(0, boundary.index);
              pending = pending.slice(boundary.index + boundary[0].length);
              if (!/^data:/m.test(event)) continue;
              if (timings.first_sse_ms === null) timings.first_sse_ms = performance.now() - started;
              if (/^event:\s*token\s*$/m.test(event) && timings.first_answer_ms === null) {
                try {
                  const data = JSON.parse(event.split(/\r?\n/).filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n'));
                  if (typeof data.text === 'string' && data.text.trim()) timings.first_answer_ms = performance.now() - started;
                } catch { /* 원본은 보존하고 해석 불가 이벤트는 답변 시점에서 제외한다. */ }
              }
            }
          };
          while (true) {
            const {value, done} = await reader.read();
            if (done) break;
            receive(decoder.decode(value, {stream:true}));
          }
          receive(decoder.decode());
          timings.response_ms = performance.now() - started;
          await window.__saveEvaluationResponse({request, status: response.status, raw, captured_at: Date.now(), timings});
        })().catch(error => window.__saveEvaluationResponse({request, error: String(error)}));
      }
      return response;
    };
  });
  return {
    waitFor(question, outputBase, timeout = 60000) {
      if (pending) throw Error('Capture already pending');
      if (fs.existsSync(outputBase + '.sse') || fs.existsSync(outputBase + '.response.json')) {
        throw Error('Existing response; refuse replay');
      }
      const promise = new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          pending = null;
          reject(Error('Response capture timed out; do not replay'));
        }, timeout);
        pending = {question, outputBase, resolve, reject, timer};
      });
      promise.catch(() => {});
      return promise;
    },
  };
}

module.exports = {installTurnCapture};
