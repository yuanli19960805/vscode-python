// Copyright (c) Microsoft Corporation. All rights reserved.
// Licensed under the MIT License.

import * as assert from 'assert';
import { promises as fs } from 'fs';
import * as path from 'path';
import { CancellationTokenSource, Uri } from 'vscode';
import {
    clearCoverageHistory,
    prepareCoverageHistory,
} from '../../../../client/testing/testController/common/coverageHistory';

suite('Accumulated test coverage', () => {
    const workspace = Uri.file('/workspace');
    const scope = { workspace, project: Uri.file('/workspace/a'), provider: 'pytest' as const, cwd: '/project' };
    const other = { ...scope, project: Uri.file('/workspace/b') };
    let cancellation: CancellationTokenSource;

    setup(() => {
        cancellation = new CancellationTokenSource();
    });
    teardown(() => {
        cancellation.dispose();
        clearCoverageHistory();
    });

    async function start(expected: string, project = scope) {
        const run = await prepareCoverageHistory(project, true, cancellation.token);
        assert.ok(run);
        assert.strictEqual(await fs.readFile(path.join(run.directory, 'previous.json'), 'utf8'), expected);
        return run;
    }

    async function save(run: Awaited<ReturnType<typeof start>>, data: string) {
        await fs.writeFile(path.join(run.directory, 'next.json'), data);
        await run.finish();
        await assert.rejects(fs.stat(run.directory), { code: 'ENOENT' });
    }

    test('keeps measurements scoped to their project and working directory', async () => {
        await save(await start('{}'), 'first');
        await save(await start('{}', other), 'second');
        await save(await start('first', { ...scope, project: Uri.file('/workspace/a') }), 'updated');
        await save(await start('{}', { ...scope, workspace: Uri.file('/different') }), 'isolated');
        await save(await start('second', other), 'updated');
        await save(await start('{}', { ...scope, cwd: '/other' }), 'changed');
    });

    test('disabling accumulation creates no files and discards the snapshot', async () => {
        await save(await start('{}'), 'first');
        assert.strictEqual(await prepareCoverageHistory(scope, false, cancellation.token), undefined);
        await save(await start('{}'), 'next');
    });

    test('clearing all projects invalidates pending results too', async () => {
        await save(await start('{}', other), 'other');
        const pending = await start('{}');
        clearCoverageHistory();
        await save(pending, 'late');
        await save(await start('{}'), 'first');
        await save(await start('{}', other), 'second');
    });

    test('cancelled or incomplete runs leave the last successful snapshot intact', async () => {
        await save(await start('{}'), 'first');
        const incomplete = await start('first');
        await incomplete.finish();
        const cancelled = await start('first');
        cancellation.cancel();
        await save(cancelled, 'partial');
        await (await start('first')).finish();
    });

    test('an older run cannot overwrite a newer result', async () => {
        const older = await start('{}');
        await save(await start('{}'), 'latest');
        await save(older, 'stale');
        await (await start('latest')).finish();
    });
});
