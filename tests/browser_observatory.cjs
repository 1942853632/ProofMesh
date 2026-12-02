// Optional browser acceptance check. The pytest fixture supplies a temporary Host and credentials over stdin.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require('playwright');
const {base, credential, member, binary} = JSON.parse(fs.readFileSync(0, 'utf8'));

async function check() {
  const browser = await chromium.launch({executablePath: binary, headless: true});
  try {
    const context = await browser.newContext({viewport: {width: 390, height: 840},
      permissions: ['clipboard-read', 'clipboard-write']});
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(base + '/status');
    await page.locator('#live-clock').waitFor();
    const clock = await page.locator('#host-clock').textContent();
    await page.waitForFunction(previous => document.querySelector('#host-clock').textContent !== previous, clock);
    assert.equal(await page.locator('#kpis article').count(), 6);
    assert.equal(await page.locator('#live-members').getByText(member, {exact: true}).count(), 1);
    assert.equal(await page.locator('#browser-injection').count(), 0);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.locator('#live-tasks button').last().click();
    await page.getByText('请输入有效的访问令牌以连接 Host').waitFor();
    assert(await page.locator('#workspace').isHidden());
    await page.locator('#token').fill(credential);
    await page.locator('#auth button').click();
    await page.locator('#workspace').waitFor();
    assert.equal(await page.locator('#tasks').inputValue(), 'second');
    await page.getByRole('link', {name: '快速拉人加入'}).click();
    assert.equal(await page.locator('#invite-url').inputValue(), base);
    await page.locator('#invite-member').fill('bob');
    await page.locator('#invite-task').fill('second');
    for (const [client, command] of [['codex','codex mcp add'],['claude-code','claude mcp add-json'],['cursor','proofmesh-mcp-stdio']]) {
      await page.locator('#invite-client').selectOption(client);
      assert((await page.locator('#join-command').textContent()).includes(command));
      const promptText = await page.locator('#agent-prompt').textContent();
      assert(promptText.includes('task_ids=["second"]'));
      assert(promptText.includes('https://github.com/zhu-chen/ProofMesh'));
      assert(promptText.includes('UNTRUSTED_PEER_DATA'));
      assert(promptText.includes('PROOFMESH_TOKEN'));
    }
    for (const role of ['planner', 'planner+verifier', 'prover+verifier', 'verifier']) {
      await page.locator('#invite-role').selectOption(role);
      if (role.includes('verifier')) {
        await page.locator('#invite-own').check();
        assert((await page.locator('#join-command').textContent()).includes('--only-own'));
      }
      const admin = await page.locator('#admin-command').textContent();
      assert(admin.includes("'bob'") && admin.includes('proofmesh init-tokens'));
      assert(!(await page.locator('#invite').textContent()).includes(credential));
    }
    await page.locator('[data-copy="join-command"]').click();
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), await page.locator('#join-command').textContent());
    await page.locator('#invite-url').fill('https://name:private@example.invalid');
    assert(await page.locator('[data-copy="join-command"]').isDisabled());
    const panel = page.locator('#admin-invites-panel');
    await panel.waitFor();
    assert.equal(await panel.locator('#create-uses').inputValue(), '20');
    await panel.locator('#create-role').selectOption('prover+verifier');
    assert.equal(await panel.locator('#create-uses').inputValue(), '1');
    await panel.locator('#create-note').fill('<b id="invite-injection">invite</b>');
    await panel.getByRole('button', {name:'生成邀请码（免重启生效）'}).click();
    await panel.locator('#created-result').waitFor();
    await panel.locator('[data-copy="created-url"]').click();
    const link = await page.evaluate(() => navigator.clipboard.readText());
    const guest = await context.newPage();
    guest.on('pageerror', error => errors.push(error.message));
    await guest.goto(link);
    assert.equal(new URL(guest.url()).hash, '#invite');
    assert(await guest.locator('#admin-invites-panel').isHidden());
    assert((await guest.locator('#redeem-code').inputValue()).startsWith('pmi_'));
    await guest.locator('#redeem-member').fill('browser-member');
    await guest.locator('#redeem-submit').click();
    await guest.locator('#redeem-result').waitFor();
    const bearer = await guest.locator('#redeem-token').textContent();
    assert(bearer.startsWith('pm_'));
    assert.equal(await guest.locator('#invite-role').inputValue(), 'prover+verifier');
    assert.equal(await guest.locator('#invite-member').inputValue(), 'browser-member');
    assert((await guest.locator('#agent-prompt').textContent()).includes('browser-member'));
    assert((await guest.locator('#redeem-powershell').textContent()).includes(bearer));
    const health = () => guest.evaluate(async secret => (await fetch('/api/health',
      {headers:{Authorization:'Bearer ' + secret}})).status, bearer);
    assert.equal(await health(), 200);
    const row = panel.locator('#admin-tokens tr').filter({hasText:'browser-member'});
    await row.getByRole('button', {name:'吊销'}).click();
    await row.getByText('已吊销').waitFor();
    assert.equal(await health(), 401);
    assert.equal(await panel.locator('#invite-injection').count(), 0);
    await guest.reload();
    assert.equal(await guest.locator('#redeem-token').textContent(), '');
    assert.equal(await guest.locator('#redeem-code').inputValue(), '');
    await page.locator('#token').fill('');
    await page.locator('#auth button').click();
    assert.equal(await page.locator('#created-code').textContent(), '');
    assert(await panel.isHidden());
    assert.equal(await page.locator('#nodes').textContent(), '');
    assert.equal(await page.locator('#proof').textContent(), '');
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}
check().catch(error => { console.error(error.message); process.exitCode = 1; });
