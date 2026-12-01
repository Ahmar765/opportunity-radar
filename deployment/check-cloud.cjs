// Read-only deployment preflight. Credentials stay inside the Firebase CLI.
const path = require('node:path');

async function main() {
  const cliRoot = process.argv[2];
  if (!cliRoot) throw new Error('Pass the installed firebase-tools directory.');
  const load = name => require(path.join(cliRoot, 'lib', name));
  const auth = load('auth.js');
  const options = { project: 'excel-automation-a35ca', nonInteractive: true };
  const account = auth.getAllAccounts().find(item => item.user.email === 'ahmar400174@gmail.com');
  if (!account) throw new Error('The requested Firebase account is not signed in.');
  auth.setActiveAccount(options, account);
  await load('requireAuth.js').requireAuth(options);
  const { Client } = load('apiv2.js');
  const checks = [
    ['billing', 'https://cloudbilling.googleapis.com', 'v1', '/projects/excel-automation-a35ca/billingInfo'],
    ['enabledServices', 'https://serviceusage.googleapis.com', 'v1', '/projects/10863949457/services?filter=state:ENABLED&pageSize=200'],
  ];
  for (const [name, urlPrefix, apiVersion, endpoint] of checks) {
    try {
      const response = await new Client({ urlPrefix, apiVersion, auth: true }).get(endpoint);
      const result = name === 'billing'
        ? { billingEnabled: response.body.billingEnabled === true }
        : { services: (response.body.services || []).map(item => item.config.name), hasMore: Boolean(response.body.nextPageToken) };
      console.log(JSON.stringify({ check: name, ...result }));
    } catch (error) {
      console.log(JSON.stringify({ check: name, error: error.message }));
      process.exitCode = 1;
    }
  }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
