import assert from 'node:assert/strict';
import test from 'node:test';

import { SessionManager } from '../src/session-manager.mjs';

test('hai account có session độc lập và gửi bằng đúng API', async () => {
  let index = 0;
  const apis = [];
  const manager = new SessionManager({
    zaloFactory: () => ({
      login: async () => {
        const ownId = `own-${++index}`;
        const api = {
          getOwnId: async () => ownId,
          listener: { on() {}, start() {}, stop() {} },
          sendMessage: async (_payload, threadId) => ({ message: { msgId: `${ownId}:${threadId}` } }),
        };
        apis.push(api);
        return api;
      },
    }),
  });
  await manager.restore('account-a', { cookie: {}, imei: 'a', userAgent: 'ua' });
  await manager.restore('account-b', { cookie: {}, imei: 'b', userAgent: 'ua' });
  const first = await manager.sendText('account-a', { thread_id: 'customer', text: 'A' });
  const second = await manager.sendText('account-b', { thread_id: 'customer', text: 'B' });
  assert.equal(first.message_id, 'own-1:customer');
  assert.equal(second.message_id, 'own-2:customer');
  assert.equal(apis.length, 2);
});

test('tin do chính tài khoản gửi KHÔNG được đẩy ngược vào hệ thống', async () => {
  // LỖI ĐÃ XẢY RA THẬT: listener đẩy mọi tin lên control plane, kể cả tin do
  // chính tài khoản này vừa gửi đi. Agent trả lời -> Zalo vọng lại -> hệ
  // thống ghi nhận như tin của KHÁCH -> agent trả lời tiếp. Ở chế độ auto
  // đó là vòng lặp vô hạn: spam khách và đốt tiền model.
  const daNhan = [];
  let onMessage = null;
  const manager = new SessionManager({
    zaloFactory: () => ({
      login: async () => ({
        getOwnId: async () => 'own-123',
        listener: {
          on(ten, handler) { if (ten === 'message') onMessage = handler; },
          start() {}, stop() {},
        },
        sendMessage: async () => ({ message: { msgId: 'm1' } }),
      }),
    }),
    onEvent: async (_accountId, event, data) => {
      if (event === 'message') daNhan.push(data);
    },
  });
  await manager.restore('account-a', { cookie: {}, imei: 'a', userAgent: 'ua' });

  // Tin của khách -> phải nhận
  await onMessage({ threadId: 'khach-1', data: { msgId: 'm-khach', uidFrom: 'khach-1', content: 'xin chào' } });
  // Tin của CHÍNH MÌNH vọng về -> phải bỏ
  await onMessage({ threadId: 'khach-1', data: { msgId: 'm-tu-minh', uidFrom: 'own-123', content: 'em là Linh đây ạ' } });

  assert.equal(daNhan.length, 1, 'chỉ tin của khách được đẩy lên');
  assert.equal(daNhan[0].msg_id, 'm-khach');
});

test('restore phiên thất bại phải đặt lại trạng thái về disconnected, không treo ở connecting', async () => {
  const suKien = [];
  const manager = new SessionManager({
    zaloFactory: () => ({
      login: async () => {
        throw new Error('Failed to fetch server info: zpw_sek bị thiếu hoặc không đúng');
      },
    }),
    onEvent: async (_accountId, event, data) => {
      suKien.push({ event, data });
    },
  });

  await assert.rejects(
    () => manager.restore('account-het-phien', { cookie: {}, imei: 'i', userAgent: 'ua' }),
    /zpw_sek/,
  );

  const st = manager.status('account-het-phien');
  assert.equal(st.status, 'disconnected');
  assert.equal(st.own_id, null);
  assert.equal(suKien.length, 0, 'không đẩy health callback đè phân loại lỗi của control plane');
});

test('restore cũ lỗi chậm không được ghi đè trạng thái phiên mới hơn cùng account', async () => {
  let rejectCu;
  let lan = 0;
  const manager = new SessionManager({
    zaloFactory: () => {
      lan += 1;
      if (lan === 1) {
        return {
          login: () => new Promise((_, reject) => { rejectCu = reject; }),
        };
      }
      return {
        login: async () => ({
          getOwnId: async () => 'own-moi',
          listener: { on() {}, start() {}, stop() {} },
        }),
      };
    },
  });

  const lanCu = manager.restore('account-race', { cookie: {}, imei: '1', userAgent: 'ua' });
  await manager.restore('account-race', { cookie: {}, imei: '2', userAgent: 'ua' });
  assert.equal(manager.status('account-race').status, 'connected');

  rejectCu(new Error('fetch failed'));
  await assert.rejects(() => lanCu, /fetch failed/);
  assert.equal(manager.status('account-race').status, 'connected');
  assert.equal(manager.status('account-race').own_id, 'own-moi');
});
