// Copyright (c) Microsoft Corporation. All rights reserved.
// Licensed under the MIT License.

import { promises as fs } from 'fs';
import * as os from 'os';
import * as path from 'path';
import { CancellationToken, Uri } from 'vscode';
import { traceWarn } from '../../../logging';
import { TestProvider } from '../../types';

type CoverageScope = {
    workspace: Uri;
    project: Uri;
    provider: TestProvider;
    cwd: string;
};
type Snapshot = { provider: TestProvider; cwd: string; data?: Buffer };

// Discovery recreates adapters when a test file is saved. Use stable URIs so
// adding a test does not discard the rest of the project's measurements.
const histories = new Map<string, Snapshot>();

export function clearCoverageHistory(): void {
    histories.clear();
}

async function removeHistoryDirectory(directory: string): Promise<void> {
    await fs.rm(directory, { recursive: true, force: true }).catch((error) => {
        traceWarn('Could not remove temporary test coverage files.', error);
    });
}

/** Pass a snapshot to one subprocess, keeping no files between runs. */
export async function prepareCoverageHistory(
    scope: CoverageScope,
    enabled: boolean | undefined,
    token: CancellationToken,
): Promise<{ directory: string; finish(): Promise<void> } | undefined> {
    const key = JSON.stringify([scope.workspace.toString(), scope.project.toString()]);
    if (!enabled) {
        histories.delete(key);
        return undefined;
    }

    const { cwd, provider } = scope;
    const previous = histories.get(key);
    const snapshot: Snapshot = { cwd, provider };
    if (previous?.cwd === cwd && previous.provider === provider) {
        snapshot.data = previous.data;
    }
    histories.set(key, snapshot);

    let directory: string | undefined;
    try {
        directory = await fs.mkdtemp(path.join(os.tmpdir(), 'python-coverage-'));
        await fs.writeFile(path.join(directory, 'previous.json'), snapshot.data ?? '{}');
    } catch (error) {
        if (directory) {
            await removeHistoryDirectory(directory);
        }
        traceWarn('Could not prepare test coverage history.', error);
        return undefined;
    }

    const runDirectory = directory;
    return {
        directory,
        async finish() {
            try {
                const data = await fs.readFile(path.join(runDirectory, 'next.json'));
                // A reset or a newer run must take precedence over a late result.
                if (!token.isCancellationRequested && histories.get(key) === snapshot) {
                    snapshot.data = data;
                }
            } catch (error) {
                // A cancelled run or a runner without coverage may produce no report.
                if ((error as NodeJS.ErrnoException).code !== 'ENOENT') {
                    traceWarn('Could not save test coverage history.', error);
                }
            } finally {
                await removeHistoryDirectory(runDirectory);
            }
        },
    };
}
