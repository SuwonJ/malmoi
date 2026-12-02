export function initMaldalmi(el, gameApiPath, currentPage) {
    const key = 'malmoi-maldalmi-session';
    let token = '', state = null, busy = false, deadline = 0, lastPoll = 0;
    try { token = sessionStorage.getItem(key) || ''; } catch {}
    const messages = {pass:'성공! 다음 플레이어 차례입니다.', fail:'유사도 미달로 LIFE가 1 감소했습니다.',
        base:'기준 단어를 포함한 단어는 사용할 수 없습니다.', duplicate:'이미 제출된 단어입니다.',
        unknown:'사전에 없는 단어입니다.', format:'한글 단어만 입력해주세요.', error:'판정 오류가 발생했습니다.', finished:'대전이 종료되었습니다.'};
    function render() {
        if (!state) return;
        el('duelBoard').hidden = false;
        el('duelBase').textContent = '기준 단어: ' + state.base;
        el('duelThreshold').textContent = `통과 기준 유사도 ${state.threshold.toFixed(4)} · 상위 ${state.rankLimit.toLocaleString()}위 기준`;
        for (let p = 0; p < 2; p++) {
            el('duelP' + (p+1)).textContent = `P${p+1} · LIFE ${state.life[p]} · 성공 ${state.success[p]}회`;
            el('duelP' + (p+1)).setAttribute('aria-current', String(!state.finished && state.turn === p));
        }
        const reasons = ['', 'LIFE 소진', '시간 초과', '최대 제출 수 도달'];
        el('duelTurn').textContent = state.finished ? `${state.winner < 0 ? '무승부' : 'P'+(state.winner+1)+' 승리'} · ${reasons[state.endReason]}` : `P${state.turn+1} 차례`;
        el('duelWord').disabled = busy || state.finished;
        el('duelSubmit').disabled = busy || state.finished;
        el('duelHistory').replaceChildren();
        for (const [index,r] of state.history.entries()) {
            const li = document.createElement('li');
            li.textContent = `${index+1}. P${r.player+1} · ${r.word} · 유사도 ${r.score.toFixed(4)} · ${r.rank ? r.rank+'위' : '순위 밖'} · ${r.passed ? '성공' : '실패'}`;
            el('duelHistory').append(li);
        }
    }
    async function request(action, data = {}) {
        if (busy) return;
        busy = true; el('duelStart').disabled = true; el('duelSubmit').disabled = true;
        if (action === 'start') el('duelFeedback').textContent = '기준 단어를 준비하고 있습니다…';
        try {
            const response = await fetch(gameApiPath('/api/maldalmi/' + action), {method:'POST',
                headers:{'Content-Type':'application/json','X-Maldalmi-Session':token},
                body:JSON.stringify(data), signal:AbortSignal.timeout(60000)});
            const result = await response.json();
            if (!response.ok) {
                if (response.status === 404) { token = ''; state = null; el('duelBoard').hidden = true; try { sessionStorage.removeItem(key); } catch {} }
                throw new Error(result.error || '대전 요청에 실패했습니다.');
            }
            state = result; token = result.sessionId;
            try { sessionStorage.setItem(key,token); } catch {}
            deadline = performance.now() + result.remainingSeconds * 1000;
            if (action !== 'state') el('duelFeedback').textContent = messages[result.status] || 'P1부터 시작합니다.';
            if (action === 'submit' && ['pass','fail'].includes(result.status)) el('duelWord').value = '';
        } catch (error) { el('duelFeedback').textContent = error.message; }
        finally { busy = false; lastPoll = performance.now(); el('duelStart').disabled = false; el('duelRecover').hidden = !token; render(); }
    }
    el('duelStart').onclick = () => {
        if (state && !state.finished && !confirm('진행 중인 대전을 끝내고 새 대전을 시작할까요?')) return;
        request('start');
    };
    el('duelRecover').onclick = () => request('state');
    el('duelForm').onsubmit = event => {event.preventDefault(); if(state) request('submit',{word:el('duelWord').value,revision:state.revision});};
    function enter() { if (currentPage() === 'maldalmi' && token) request('state'); }
    window.addEventListener('hashchange',enter); enter();
    setInterval(() => {
        if (!state || el('page-maldalmi').hidden) return;
        const left = state.finished ? 0 : Math.max(0, Math.ceil((deadline-performance.now())/1000));
        el('duelClock').textContent = left;
        if (!state.finished && !busy && performance.now()-lastPoll >= (left === 0 ? 2500 : 5000)) request('state');
    },250);
}
