import { initEconomy } from "./economy.js";
import { initMaldalmi } from "./maldalmi.js";

export function mountGame(root, { integratedGame = false } = {}) {
    const $ = id => root.querySelector("#" + id);
    const gameApiPath = path => integratedGame ? '/game' + path : path;
    const currentPage = () => {
        const hash = location.hash.slice(1);
        if (!integratedGame) return hash;
        if (hash === 'game') return new URLSearchParams(location.search).has('room') ? 'friends' : 'game';
        return hash.startsWith('game/') ? hash.slice(5) : null;
    };

    // One persistent guest identity per browser; opening tabs never resets attempts.
    const SESSION_KEY = 'mallangi.session.v1';
    let sessionId = '';
    let busy = false;
    let finished = true;
    let submitted = [];
    let roomCode = null;
    let roomPolling = false;
    let currentState = null;
    let currentRank = null;

    async function request(path, data) {
        const response = await fetch(gameApiPath(path), {
            method: 'POST', headers: {
                'Content-Type': 'application/json',
                'X-Mallangi-Session': sessionId
            },
            body: JSON.stringify(data)
        });
        const result = await response.json();
        if (!response.ok || result.error) {
            const error = new Error(result.error || '서버 오류');
            error.status = response.status;
            throw error;
        }
        if (result.sessionId) {
            sessionId = result.sessionId;
            saveSession(sessionId);
        }
        return result;
    }

    function feedback(message, error = false) {
        $('feedback').textContent = message;
        $('feedback').classList.toggle('error', error);
        $('menuFeedback').textContent = message;
        $('menuFeedback').classList.toggle('error', error);
        $('menuFeedback').hidden = activePage === 'game' || !message;
    }

    function lock(value) {
        busy = value;
        $('guessInput').disabled = value || finished;
        $('submitButton').disabled = value || finished;
        $('restartButton').disabled = value;
        $('resultRestartButton').disabled = value;
        $('createRoomButton').disabled = value;
        $('joinRoomButton').disabled = value;
        $('saveNameButton').disabled = value;
        $('recoverButton').disabled = value;
    }

    function render(state) {
        const justFinished = state.finished && !currentState?.finished;
        currentState = state;
        submitted = state.history || [];
        if (roomCode !== state.roomCode) {
            $('roomPlayers').replaceChildren();
            currentRank = null;
            $('roomResultSummary').textContent = '';
            $('roomSyncStatus').textContent = state.roomCode ? '참가자 목록을 불러오는 중…' : '';
        }
        roomCode = state.roomCode;
        $('roomPlayersPanel').hidden = !roomCode;
        $('roomStatus').textContent = state.roomCode
            ? `참가 중인 방: ${state.roomCode} · 최대 6명`
            : '현재 혼자 플레이 중입니다.';
        $('restartButton').textContent = state.roomCode ? '방 나가기 · 오늘 기록 유지' : '오늘 기록 새로고침';
        $('resultRestartButton').textContent = '오늘 기록 확인';
        finished = state.finished;
        $('cards').replaceChildren();
        state.cards.forEach((card, index) => {
            const article = document.createElement('article');
            article.className = 'word-card';
            article.innerHTML = '<div class="card-number"></div><div class="card-word"></div><div class="card-bottom"><span class="score-label">유사도</span><span class="score"></span></div>';
            article.querySelector('.card-number').textContent = integratedGame ? String(index + 1).padStart(2, "0") : `CARD 0${index + 1}`;
            article.querySelector('.card-word').textContent = card.word;
            article.querySelector('.score').textContent = card.score.toFixed(2);
            const hint = document.createElement('p');
            hint.className = 'side-text';
            const sortedScores = state.cards.map(c => c.score).sort((a,b) => b-a);
            hint.textContent = (card.band ? `유사도 구간: ${card.band}` : ['가까운 단서', '중간 단서', '먼 단서'][sortedScores.indexOf(card.score)] || '단서') + (card.locked ? ' · 교환 잠금' : '');
            article.append(hint);
            if (roomCode) {
                const share = document.createElement('button');
                share.className = 'restart';
                share.textContent = '친구방에 공유';
                share.onclick = () => start('/api/cards/share', {index, cardId: card.id});
                article.append(share);
            }
            $('cards').append(article);
        });
        $('attempts').replaceChildren();
        for (let i = 0; i < 5; i++) {
            const dot = document.createElement('span');
            dot.className = 'attempt-dot' + (i >= state.remaining ? ' used' : '');
            $('attempts').append(dot);
        }
        $('attempts').setAttribute('aria-label', `남은 제출 기회 ${state.remaining}회`);
        $('historyCount').textContent = `${submitted.length} / 5`;
        $('historyList').replaceChildren();
        [...submitted].sort((a,b) => b.score-a.score).forEach((item, i) => {
            const row = document.createElement('li');
            row.className = 'history-item';
            for (const [className, text] of [
                ['history-rank', String(i + 1).padStart(2, '0')],
                ['history-word', item.word],
                ['history-score', item.status === 'correct' ? '정답' : item.score.toFixed(2)]
            ]) {
                const span = document.createElement('span');
                span.className = className;
                span.textContent = text;
                row.append(span);
            }
            $('historyList').append(row);
        });
        if (!submitted.length) {
            const empty = document.createElement('li');
            empty.className = 'empty';
            empty.textContent = '아직 제출한 단어가 없습니다.';
            $('historyList').append(empty);
        }
        $('gameStatus').textContent = finished ? `게임 완료 · ${state.won ? '승리' : '패배'}` : '게임 진행 중';
        $('gameStatus').classList.toggle('finished', finished);
        $('resultPanel').hidden = !finished;
        if (finished) {
            $('resultPanel').classList.toggle('lost', !state.won);
            $('resultIcon').textContent = state.won ? '✓' : '!';
            $('resultTitle').textContent = state.won ? '정답을 찾았습니다!' : '기회를 모두 사용했어요.';
            $('resultText').textContent = '정답은 다음 날 한국 시간 오전 0시에 공개됩니다.';
            if (justFinished && activePage === 'game') $('resultPanel').focus();
        }
        renderSocial(state);
        economy.renderEconomy(state);
    }

    async function start(path = '/api/start', data = {}) {
        if (busy) return;
        if (path === '/api/rooms/create' || path === '/api/rooms/join') {
            const name = $('nicknameInput').value.trim();
            if (name) {
                if (!validName(name)) return;
                data = { ...data, name };
            }
        }
        lock(true);
        try {
            const state = await request(path, data);
            $('guessInput').value = '';
            render(state);
            feedback(path === '/api/shop' ? '꾸미기를 적용했습니다.'
                : path === '/api/cards/share' ? '친구방에 카드를 공유했습니다.'
                : path === '/api/register' ? '현재 기록으로 가입했습니다.'
                : path === '/api/login' ? '로그인하여 기록을 불러왔습니다.'
                : 'MALANGI 게임과 기록을 불러왔습니다.');
        } catch (error) {
            feedback(`시작 실패: ${error.message}`, true);
        } finally {
            lock(false);
            refreshRoom();
        }
    }

    $('guessForm').addEventListener('submit', async event => {
        event.preventDefault();
        if (busy || finished || event.isComposing) return;
        const word = $('guessInput').value.trim().normalize('NFC');
        if (!word || new TextEncoder().encode(word).length >= 64) {
            feedback('1~63바이트의 단어를 입력해주세요. 한글은 보통 한 글자에 3바이트입니다.', true);
            return;
        }
        lock(true);
        try {
            const state = await request('/api/guess', { word });
            render(state);
            const messages = {
                correct: '정답입니다!', wrong: `오답입니다. 유사도 ${state.score.toFixed(2)}`,
                duplicate: '이미 제출한 단어입니다. 기회는 유지됩니다.',
                unknown: '등록되지 않았거나 유효한 벡터가 없는 단어입니다. 기회는 유지됩니다.',
                invalid: '올바른 단어를 입력해주세요.', finished: '이미 종료된 게임입니다.',
                error: `엔진 오류 (${state.engineStatus}). 기회는 유지됩니다.`
            };
            feedback(messages[state.status], !['correct', 'wrong'].includes(state.status));
            $('guessInput').value = '';
        } catch (error) {
            feedback(`요청 실패: ${error.message}. 서버 상태를 확인한 뒤 다시 시작해주세요.`, true);
            finished = true;
        } finally {
            lock(false);
            refreshRoom();
            if (!finished) $('guessInput').focus();
        }
    });
    $('restartButton').addEventListener('click', () => start(roomCode ? '/api/rooms/leave' : '/api/start'));
    $('resultRestartButton').addEventListener('click', () => start());
    $('guessInput').setAttribute('aria-label', '정답 단어');
    $('todayDate').textContent = new Intl.DateTimeFormat('ko-KR', {
        timeZone: 'Asia/Seoul', year: 'numeric', month: 'long', day: 'numeric'
    }).format(new Date());
    if (!integratedGame) root.querySelector('.demo-badge').textContent = 'DAILY PLAY';
    const roomPanel = document.createElement('section');
    roomPanel.className = 'panel side-panel';
    roomPanel.setAttribute('aria-label', '친구방');
    roomPanel.innerHTML = `
        <div class="side-title">친구와 같은 단어 맞히기</div>
        <form id="nicknameForm" style="margin-top:18px">
            <label class="side-text" for="nicknameInput">내 닉네임 (선택, 최대 12자)</label>
            <input class="word-input" id="nicknameInput" placeholder="예: 말랑구름"
                maxlength="24" autocomplete="off" style="width:100%;margin-top:8px">
            <button class="restart" id="saveNameButton" type="submit">닉네임 저장</button>
            <p class="side-text" id="nicknameStatus" role="status"></p>
        </form>
        <p class="side-text" id="roomStatus" role="status">현재 혼자 플레이 중입니다.</p>
        <div id="roomPlayersPanel" hidden>
            <div class="side-title">친구방 현재 순위</div>
            <p class="side-text">정답을 맞힌 제출 횟수가 적을수록 높은 순위입니다. 같은 횟수는 공동 순위이며, 중복·미등록 단어는 세지 않습니다.</p>
            <ul id="roomPlayers" class="history-list"></ul>
            <p id="roomResultSummary" class="side-text"></p>
            <p id="roomSyncStatus" class="side-text" role="status"></p>
        </div>
        <button class="restart" id="createRoomButton" type="button">새 방 만들기</button>
        <button class="restart" id="recoverButton" type="button">현재 게임 다시 불러오기</button>
        <form id="joinRoomForm" style="margin-top:18px">
            <label class="side-text" for="roomCodeInput">친구의 방 코드</label>
            <input class="word-input" id="roomCodeInput" placeholder="영문·숫자 6자리"
                maxlength="6" autocomplete="off" autocapitalize="characters"
                style="width:100%;margin-top:8px;text-transform:uppercase">
            <button class="restart" id="joinRoomButton" type="submit">코드로 참가</button>
        </form>
        <button class="restart" id="inviteButton" type="button">초대 링크 복사</button>
        <div id="sharedCards" class="side-text" aria-live="polite"></div>
        <div id="weeklyRanking" class="side-text"></div>
        <div id="missions" class="side-text"></div>
        <p class="side-text">방 이동·새로고침은 오늘의 카드와 제출 기회를 초기화하지 않습니다. 최대 6명이 서로 단서를 공유할 수 있습니다.</p>
    `;
    $('page-friends').append(roomPanel);
    function validName(name) {
        if ([...name].length < 1 || [...name].length > 12) {
            $('nicknameStatus').textContent = '닉네임은 1~12자로 입력해주세요.';
            return false;
        }
        return true;
    }
    $('nicknameForm').addEventListener('submit', async event => {
        event.preventDefault();
        if (busy) return;
        const name = $('nicknameInput').value.trim();
        if (!validName(name)) return;
        lock(true);
        try {
            const result = await request('/api/profile', { name });
            $('nicknameStatus').textContent = `저장한 닉네임: ${result.name}`;
        } catch (error) {
            $('nicknameStatus').textContent = `저장 실패: ${error.message}`;
        } finally {
            lock(false);
            refreshRoom();
        }
    });
    $('createRoomButton').addEventListener('click', () => start('/api/rooms/create'));
    $('joinRoomForm').addEventListener('submit', event => {
        event.preventDefault();
        const code = $('roomCodeInput').value.trim().toUpperCase();
        if (!/^[A-Z0-9]{6}$/.test(code)) {
            feedback('방 코드는 영문과 숫자 6자리입니다.', true);
            return;
        }
        start('/api/rooms/join', { code });
    });
    async function refreshRoom() {
        if (!roomCode || busy || roomPolling) return;
        const expectedRoom = roomCode;
        const expectedSession = sessionId;
        roomPolling = true;
        try {
            // Keep status requests separate from gameplay requests: an old status
            // response must not overwrite the current session after a room change.
            const response = await fetch(gameApiPath('/api/rooms/status'), {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-Mallangi-Session': expectedSession },
                body: '{}',
                signal: AbortSignal.timeout(15000)
            });
            const state = await response.json();
            if (roomCode !== expectedRoom || sessionId !== expectedSession) return;
            if (!response.ok) throw new Error(state.error || '참가자 조회 실패');
            if (state.roomCode !== roomCode) return;
            currentRank = state.players.find(p => p.isMe)?.rank || null;
            if (currentState && state.profile) {
                currentState.profile = state.profile;
                if (state.economy) { currentState.economy = state.economy; currentState.cards = state.economy.cards; }
                render(currentState);
            }
            economy.renderTrading(state);
            $('roomPlayers').replaceChildren();
            for (const player of state.players) {
                const row = document.createElement('li');
                row.className = 'history-item';
                row.style.gridTemplateColumns = 'minmax(0, 1fr)';
                const name = document.createElement('span');
                name.className = 'history-word';
                name.textContent = `${player.rank ? player.rank + '위 · ' : ''}${player.name} · #${player.number}${player.isMe ? ' (나)' : ''}`;
                name.style.overflowWrap = 'anywhere';
                const status = document.createElement('span');
                status.className = 'history-score';
                status.textContent = player.won ? `${player.attemptsUsed}번 만에 성공 ✓`
                    : player.finished ? '5번 제출 · 기회 소진'
                    : `${player.attemptsUsed}번 제출 · 남은 ${player.remaining}회`;
                row.append(name, status);
                $('roomPlayers').append(row);
            }
            const successCount = state.players.filter(player => player.won).length;
            $('roomResultSummary').textContent = state.allFinished
                ? `현재 참가자 모두 종료 · ${successCount}명 성공`
                : `${successCount}명 성공 · 다른 참가자의 도전이 진행 중입니다.`;
            $('roomSyncStatus').textContent = `${state.players.length} / ${state.maxPlayers}명 · 3초마다 갱신`;
            $('sharedCards').textContent = '공유 단서: ' + (state.sharedCards.map(c => `${c.name}: ${c.word} (${c.score.toFixed(2)})`).join(' · ') || '아직 없습니다.');
            $('weeklyRanking').textContent = '이번 주 랭킹: ' + state.weeklyRanking.map((p,i) => `${i+1}. ${p.name} ${p.points}점 · ${p.weekWins}승 · ${p.streak}일 연속`).join(' / ');
            $('missions').textContent = '협동 미션: ' + state.missions.map(m => `${m.complete ? '✓' : '○'} ${m.name} ${m.value}/${m.target}`).join(' / ');
        } catch (error) {
            if (roomCode === expectedRoom && sessionId === expectedSession) {
                $('roomSyncStatus').textContent = `목록 갱신 실패: ${error.message}`;
            }
        } finally {
            roomPolling = false;
        }
    }
    function saveSession(token) {
        try {
            if (token) localStorage.setItem(SESSION_KEY, token);
            else localStorage.removeItem(SESSION_KEY);
            sessionStorage.removeItem(SESSION_KEY);
        } catch {
            // Storage-disabled browsers can still play for the lifetime of the page.
        }
    }

    async function recover() {
        if (busy) return;
        if (!sessionId) return start();
        lock(true);
        let expired = false;
        try {
            const state = await request('/api/state', {});
            $('nicknameInput').value = state.name;
            $('guessInput').value = '';
            render(state);
            feedback('기록을 불러왔습니다.');
        } catch (error) {
            if (error.status === 409) {
                sessionId = '';
                saveSession('');
                expired = true;
            } else {
                feedback(`복구 실패: ${error.message}. 서버 연결을 확인한 뒤 다시 불러오세요.`, true);
            }
        } finally {
            lock(false);
        }
        if (expired) {
            await start();
            feedback('이전 게임이 만료되어 새 게임을 시작했습니다.', true);
        } else {
            refreshRoom();
        }
    }

    async function boot() {
        lock(true);
        let saved = '';
        try { saved = localStorage.getItem(SESSION_KEY) || sessionStorage.getItem(SESSION_KEY) || ''; } catch {}
        sessionId = saved;
        if (!saved) saveSession('');
        lock(false);
        if (saved) await recover();
        else await start();
        const invite = new URLSearchParams(location.search).get('room');
        if (invite && /^[A-Z0-9]{6}$/.test(invite) && invite !== roomCode) {
            await start('/api/rooms/join', {code: invite});
        }
    }

    const socialPanel = document.createElement('section');
    socialPanel.className = 'panel side-panel';
    socialPanel.innerHTML = `<h2 class="side-title">나의 활동</h2>
        <p id="dailyInfo" class="side-text"></p><p id="profileInfo" class="side-text"></p>
        <p id="ownedItems" class="side-text"></p><div id="shopItems"></div>
        <details><summary>일일 기록</summary><div id="dailyRecords" class="side-text"></div></details>
        <button id="shareResult" class="restart" type="button">정답 없는 결과 이미지 저장</button>
        <img id="resultPreview" alt="정답과 단서가 없는 나의 말랑이 결과 카드" hidden style="width:100%;height:auto">
        <a id="resultDownload" class="restart" hidden>결과 PNG 내려받기</a>
        <form id="accountForm"><h3 class="side-title">기록을 계정에 보관</h3>
        <label>아이디<input id="accountName" class="word-input" autocomplete="username" minlength="3" maxlength="32" required></label>
        <label>비밀번호<input id="accountPassword" class="word-input" type="password" autocomplete="current-password" minlength="10" maxlength="128" required></label>
        <button class="restart" type="submit">현재 기록으로 가입</button>
        <button id="loginButton" class="restart" type="button">기존 계정 로그인</button>
        <p class="side-text">게스트로 바로 플레이할 수 있습니다. 공용 PC에서는 계정 정보를 입력하지 마세요.</p></form>`;
    $('page-records').append(socialPanel);
    $('shopPanel').append($('ownedItems'), $('shopItems'));
    $('accountPanel').append($('nicknameForm'), $('accountForm'));
    $('todayDate').after($('dailyInfo'));
    function renderSocial(state) {
        if (!state.profile) return;
        const p = state.profile;
        $('shopBalance').textContent = `보유 코인: ${p.coins} · 보유 아이템은 무료로 다시 적용할 수 있습니다.`;
        $('dailyInfo').textContent = state.yesterdayAnswer ? `어제의 정답 · ${state.yesterdayAnswer}` : '';
        $('profileInfo').textContent = `${p.registered ? p.coins + ' 코인' : '게스트 · 계정 연동 후 지갑 이용'} · ${p.wins}승 · ${p.streak}일 연속 · 누적 ${p.totalDays}일 · 공유 ${p.sharedCount}회`;
        $('ownedItems').textContent = '보유 꾸미기: ' + (p.owned.map(i => p.shop[i]?.name || i).join(', ') || '없음');
        $('dailyRecords').textContent = Object.entries(p.records).sort((a,b) => b[0].localeCompare(a[0])).map(([d,r]) => `${d}: ${r.won ? '성공' : r.finished ? '종료' : '참여'} · ${r.attempts}회 제출 · 추가 힌트 ${r.hints}개`).join(' / ');
        $('shopItems').replaceChildren();
        const items = {...p.shop};
        for (const id of p.owned) if (!items[id]) items[id] = {name:id, price:0};
        for (const [id, item] of Object.entries(items)) {
            const button = document.createElement('button');
            button.className = 'restart';
            button.textContent = `${item.name} · ${p.owned.includes(id) ? '적용' : item.price + ' 코인'}`;
            button.onclick = () => start('/api/shop', {item: id});
            $('shopItems').append(button);
        }
        (integratedGame ? root : document.body).style.background = p.equipped.theme === 'theme-ocean' ? '#e8f4ff' : p.equipped.theme === 'theme-forest' ? '#eaf5ed' : '';
        socialPanel.style.background = p.equipped.profile === 'profile-lavender' ? '#eee7ff' : '';
        root.querySelectorAll('.word-card').forEach(c => {c.style.borderColor = p.equipped.card === 'card-gold' ? '#c9a227' : '';});
        $('gameStatus').textContent = (state.finished ? `게임 완료 · ${state.won ? '승리' : '패배'}` : '게임 진행 중') + (p.equipped.name ? ' ★' : '') + (p.equipped.title ? ' · ' + (p.shop[p.equipped.title]?.name || p.equipped.title) : '');
        $('shareResult').disabled = !state.finished;
    }
    $('inviteButton').onclick = async () => {
        if (!roomCode) return feedback('먼저 친구방을 만들어주세요.');
        const url = new URL(integratedGame ? '/?concept=d2#game/friends' : location.href, location.origin);
        if (!integratedGame) { url.search = ''; url.hash = 'friends'; }
        url.searchParams.set('room', roomCode);
        try { await navigator.clipboard.writeText(url.href); feedback('초대 링크를 복사했습니다.'); }
        catch { feedback(`초대 링크: ${url.href}`); }
    };
    async function account(path) {
        await start(path, {username: $('accountName').value.trim(), password: $('accountPassword').value});
        $('accountPassword').value = '';
    }
    $('accountForm').onsubmit = event => {event.preventDefault(); account('/api/register');};
    $('loginButton').onclick = () => account('/api/login');
    $('shareResult').onclick = async () => {
        const s = currentState;
        if (!s?.finished) return;
        const canvas = document.createElement('canvas'); canvas.width = 900; canvas.height = 650;
        const ctx = canvas.getContext('2d'); ctx.fillStyle = '#f4f1ff'; ctx.fillRect(0,0,900,650);
        ctx.fillStyle = '#32254c'; ctx.font = 'bold 42px sans-serif'; ctx.fillText('말랑이',50,90);
        ctx.font = '30px sans-serif';
        const received = s.profile.records[s.day]?.received.length || 0;
        const lines = [s.won ? '오늘의 추리 성공!' : '오늘의 도전 완료', `5번 중 ${s.history.length}번 제출`, `공유받은 단서 ${received}개`, currentRank ? `친구방 ${currentRank}위` : '함께하는 단어 추리', s.day, location.origin];
        lines.forEach((line,i) => ctx.fillText(line,50,165+i*65));
        const url = canvas.toDataURL('image/png');
        $('resultPreview').src = url; $('resultPreview').hidden = false;
        const a = $('resultDownload'); a.href = url; a.download = `mallangi-${s.day}.png`; a.hidden = false;
        feedback('결과 이미지가 준비되었습니다. 내려받기 링크를 누르거나 이미지를 길게 눌러 저장하세요.');
    };
    setInterval(() => {
        const day = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Seoul'}).format(new Date());
        if (currentState && currentState.day !== day && !busy) recover();
    }, 30000);
    $('recoverButton').addEventListener('click', recover);
    setInterval(refreshRoom, 3000);
    let activePage = 'dictionary';
    let gameBooted = false;
    function showPage(focus = false) {
        const pages = {dictionary:'역사전', similar:'유사어', bridge:'단어 다리', maldalmi:'MALDALMI', game:'MALANGI', friends:'친구방', records:'내 기록', wallet:'상금·지갑', shop:'꾸미기', account:'계정'};
        const key = currentPage();
        if (key === null) return;
        activePage = Object.hasOwn(pages, key) ? key : (integratedGame ? 'game' : 'dictionary');
        root.querySelector('.hero').hidden = activePage !== 'game';
        root.querySelector('.layout').hidden = activePage !== 'game';
        for (const name of ['dictionary', 'similar', 'bridge', 'maldalmi', 'friends', 'records', 'wallet', 'shop', 'account']) $('page-' + name).hidden = name !== activePage;
        root.querySelectorAll('.page-menu a').forEach(link => {
            if ((link.dataset.gamePage || link.hash.slice(1)) === activePage) link.setAttribute('aria-current', 'page');
            else link.removeAttribute('aria-current');
        });
        $('menuFeedback').hidden = true;
        if (!integratedGame) {
            document.title = `말모이 | ${pages[activePage]}`;
            $('headerPageTitle').textContent = pages[activePage];
            root.querySelector('.demo-badge').textContent =
                ['dictionary', 'similar', 'bridge'].includes(activePage) ? 'WORD SEARCH' :
                activePage === 'maldalmi' ? '2 PLAYER' : 'DAILY PLAY';
        }
        if (!gameBooted && ['game', 'friends', 'records', 'wallet', 'shop', 'account'].includes(activePage)) {
            gameBooted = true;
            boot();
        }
        if (focus) {
            const heading = activePage === 'game' ? root.querySelector('.hero h1') : $('title-' + activePage);
            heading.setAttribute('tabindex', '-1'); heading.focus({preventScroll:true});
            window.scrollTo(0, 0);
        }
    }
    window.addEventListener('hashchange', () => showPage(true));
    for (const [name, action] of [['dictionary', 'search'], ['similar', 'similar'], ['bridge', 'bridge']]) {
        const form = $(name + 'Form');
        form.addEventListener('submit', async event => {
            event.preventDefault();
            const status = $(name + 'Status'), list = $(name + 'Results');
            const button = form.querySelector('[type="submit"]');
            if (button.disabled) return;
            const data = {query: $(name + 'Query').value.trim()};
            if (name === 'bridge') data.target = $('bridgeTarget').value.trim();
            button.disabled = true; list.replaceChildren(); status.textContent = '사전에서 찾고 있습니다…';
            form.setAttribute('aria-busy', 'true');
            try {
                const response = await fetch(gameApiPath('/api/dictionary/' + action), {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
                const result = await response.json();
                if (!response.ok) throw new Error(result.error || '검색 요청에 실패했습니다.');
                status.textContent = result.message || `${result.results.length}개 결과 · ${result.scoring} (점수는 확률이 아닙니다.)`;
                for (const [index, row] of result.results.entries()) {
                    const item = document.createElement('li');
                    const heading = document.createElement('h2'); heading.textContent = `${index + 1}. ${row.word}`;
                    item.append(heading);
                    if (row.definition) { const p = document.createElement('p'); p.textContent = row.definition; item.append(p); }
                    const score = document.createElement('small');
                    score.textContent = `${name === 'dictionary' ? '검색 점수' : name === 'bridge' && index === 0 ? '출발점' : '유사도'} ${row.score.toFixed(3)}${row.wordType ? ' · ' + row.wordType : ''}`;
                    item.append(score);
                    if (name === 'dictionary') {
                        const more = document.createElement('button'); more.type = 'button'; more.className = 'restart'; more.textContent = '이 단어의 유사어';
                        more.onclick = () => { $('similarQuery').value = row.word; location.hash = 'similar'; $('similarForm').requestSubmit(); };
                        item.append(document.createElement('br'), more);
                    }
                    list.append(item);
                }
            } catch (error) { status.textContent = error.message; }
            finally { button.disabled = false; form.removeAttribute('aria-busy'); }
        });
    }
    $('bridgeSwap').onclick = () => { const value = $('bridgeQuery').value; $('bridgeQuery').value = $('bridgeTarget').value; $('bridgeTarget').value = value; };
    const economy = initEconomy(root, {
        $, request, render, refreshRoom, feedback, isBusy: () => busy, getState: () => currentState
    });
    if (integratedGame) {
        $('title-maldalmi').textContent = '말달미';
        root.querySelector('.page-menu a[href="#game"]').textContent = '말랑이';
        root.querySelector('.page-menu a[href="#maldalmi"]').textContent = '말달미';
        for (const link of root.querySelectorAll('a[href^="#"]')) {
            const page = link.hash.slice(1);
            if (['dictionary', 'similar', 'bridge'].includes(page)) continue;
            link.dataset.gamePage = page;
            link.hash = 'game/' + page;
        }
    }
    initMaldalmi($, gameApiPath, currentPage);
    showPage();
    if (!integratedGame && new URLSearchParams(location.search).has('room') && !gameBooted) location.hash = 'friends';
}
