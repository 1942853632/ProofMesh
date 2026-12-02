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
    await page.locator('#token').fill('');
    await page.locator('#auth button').click();
    assert.equal(await page.locator('#nodes').textContent(), '');
    assert.equal(await page.locator('#proof').textContent(), '');
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}
check().catch(error => { console.error(error.message); process.exitCode = 1; });
