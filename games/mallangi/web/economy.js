export function initEconomy(root, { $, request, render, refreshRoom, feedback, isBusy, getState }) {
    const panel = document.createElement('section'); panel.className = 'panel side-panel';
    panel.innerHTML = `
        <h2 class="side-title">오늘의 상금</h2>
        <p id="prizeSummary"></p>
        <p id="prizeClock" class="side-text"></p>
        <p id="prizeEligibility" class="side-text"></p>
        <div class="prize-actions">
            <button id="extraCard" class="restart" type="button">추가 카드 · 30코인</button>
            <a class="restart" href="#wallet">지갑 내역</a>
        </div>
        <details class="prize-rules">
            <summary>참여 조건</summary>
            <p class="side-text">한국 시간 자정 전에 계정을 연결한 정답자에게 상금을 균등 배분합니다. 지갑·추가 카드·교환은 계정 전용입니다. 코인은 유료 구매하거나 현금으로 바꿀 수 없습니다.</p>
        </details>`;
    root.querySelector('.today-panel').after(panel);
    const trade = document.createElement('section'); trade.className = 'panel side-panel';
    trade.innerHTML = '<h2 class="side-title">카드 교환</h2><p class="side-text">같은 방에서 추리 중인 계정끼리 하루 2회. 제안은 10분 후 만료됩니다. 내 카드와 차액은 결정될 때까지 잠깁니다. 상대 카드는 구간만 공개됩니다.</p><form id="tradeForm" class="dictionary-form"><label for="tradeGive">내가 내놓을 카드</label><select id="tradeGive" class="word-input" required></select><label for="tradeWant">상대에게 받을 카드</label><select id="tradeWant" class="word-input" required></select><label for="tradeCoins">내가 추가로 지급할 코인 (0~20)</label><input id="tradeCoins" class="word-input" type="number" min="0" max="20" step="1" value="0" required><button id="tradePropose" class="restart" type="submit">교환 제안</button></form><p id="tradeNotice" role="status"></p><div id="tradeOffers"></div>';
    $('page-friends').append(trade);
    let closesAt = 0, signature = '', tradeBusy = false;
    const renderEconomy = state => {
        const e = state.economy; if (!e) return;
        closesAt = e.closesAt;
        $('prizeSummary').textContent = `${e.pool.toLocaleString()}코인 · 정답자 ${e.winnerCount}명`;
        $('prizeEligibility').textContent = e.registered ? (e.eligible ? '상금 정산 대기' : '') : '상금 참여에는 계정이 필요합니다.';
        $('extraCard').disabled = !e.registered || state.finished || e.bought || e.available < 30 || isBusy();
        $('extraCard').textContent = e.bought ? '오늘 추가 카드 구매 완료' : '추가 카드 · 30코인';
        $('walletSummary').textContent = e.registered ? `잔액 ${state.profile.coins} · 사용 가능 ${e.available} · 교환 잠금 ${e.reserved}코인 · 오늘 교환 ${e.trades}/2회` : '계정 메뉴에서 가입하면 지갑을 이용할 수 있습니다.';
        $('shopBalance').textContent = e.registered ? `사용 가능 ${e.available}코인 · 교환 잠금 ${e.reserved}코인` : '계정 연동 후 이용할 수 있습니다.';
        const y=e.yesterday;
        $('prizeYesterday').textContent = y ? `${y.day}: 정답자 ${y.winnerCount}명 · 1인당 ${y.payout}코인 · 이월 ${y.carry}코인` : '아직 정산 내역이 없습니다.';
        $('walletLedger').replaceChildren();
        if (e.registered) for (const entry of [...(state.profile.ledger || [])].reverse()) {
            const li=document.createElement('li'); li.textContent = `${new Date(entry.time*1000).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})} · ${entry.label} · ${entry.amount >= 0 ? '+' : ''}${entry.amount} · 잔액 ${entry.balance}`; $('walletLedger').append(li);
        }
        if (state.won) $('resultText').textContent = e.eligible ? `상금 정산 대기 · 현재 ${e.winnerCount}명 · ${e.pool}코인. KST 자정에 최종 인원으로 정산합니다.` : '정답 성공! 오늘 자정 전에 계정을 연동해야 상금에 포함됩니다.';
    };
    async function action(path, data={}) {
        if (tradeBusy || isBusy()) return;
        tradeBusy=true; $('tradePropose').disabled=true; $('extraCard').disabled=true;
        try { const state=await request(path,data); render(state); $('tradeNotice').textContent='요청을 처리했습니다. 교환 상태를 확인해주세요.'; signature=''; await refreshRoom(); }
        catch(error) { $('tradeNotice').textContent=error.message; feedback(error.message,true); }
        finally { tradeBusy=false; $('tradePropose').disabled=false; if (getState()) renderEconomy(getState()); }
    }
    $('extraCard').onclick=()=>action('/api/cards/buy');
    const renderTrading = state => {
        const e=state.economy; if(!e) return;
        const sig=JSON.stringify([e.cards,state.tradeMembers,state.tradeOffers]);
        if(sig===signature) return; signature=sig;
        const oldGive=$('tradeGive').value, oldWant=$('tradeWant').value;
        $('tradeGive').replaceChildren(); $('tradeWant').replaceChildren();
        for(const c of e.cards.filter(c=>!c.locked)) { const o=document.createElement('option'); o.value=c.id; o.textContent=`${c.word} · ${c.band}`; $('tradeGive').append(o); }
        for(const p of state.tradeMembers || []) if(p.canTrade) for(const c of p.cards.filter(c=>!c.locked)) { const o=document.createElement('option'); o.value=c.id; o.dataset.player=p.id; o.textContent=`${p.name} · ${c.band} 구간`; $('tradeWant').append(o); }
        if([...$('tradeGive').options].some(o=>o.value===oldGive)) $('tradeGive').value=oldGive;
        if([...$('tradeWant').options].some(o=>o.value===oldWant)) $('tradeWant').value=oldWant;
        $('tradeOffers').replaceChildren();
        const labels={pending:'대기 중',accepted:'교환 완료',rejected:'거절',cancelled:'취소',expired:'만료'};
        for(const offer of state.tradeOffers || []) {
            const item=document.createElement('div'); item.className='panel side-panel';
            const text=document.createElement('p'); text.textContent=`${offer.name} · ${offer.incoming ? '받은 제안' : '보낸 제안'} · 제안자 ${offer.giveBand} ↔ 수신자 ${offer.wantBand} · 제안자가 ${offer.coins}코인 지급 · ${labels[offer.status]} · 만료 ${new Date(offer.expires*1000).toLocaleTimeString('ko-KR')}`; item.append(text);
            if(offer.status==='pending') for(const [a,label] of (offer.incoming ? [['accept','수락'],['reject','거절']] : [['cancel','취소']])) { const b=document.createElement('button'); b.className='restart'; b.type='button'; b.textContent=label; b.onclick=()=>action('/api/trades/'+a,{offer:offer.id}); item.append(b); }
            $('tradeOffers').append(item);
        }
    };
    $('tradeForm').onsubmit=event=>{event.preventDefault(); const target=$('tradeWant').selectedOptions[0]; if(!target) return feedback('교환 가능한 상대 카드가 없습니다.',true); action('/api/trades/offer',{give:$('tradeGive').value,want:target.value,player:target.dataset.player,coins:Number($('tradeCoins').value)});};
    setInterval(() => {
        if (!closesAt) return;
        const minutes = Math.max(0, Math.ceil((closesAt - Date.now() / 1000) / 60));
        $('prizeClock').textContent = minutes
            ? `마감까지 ${Math.floor(minutes / 60)}시간 ${minutes % 60}분`
            : '마감';
    }, 1000);
    if (getState()) renderEconomy(getState());
    return { renderEconomy, renderTrading };
}
