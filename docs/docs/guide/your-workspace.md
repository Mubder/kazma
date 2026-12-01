---
id: your-workspace
title: "Your workspace: where Kazma keeps your projects"
sidebar_label: Your workspace
description: The projects folder where Kazma creates and clones your projects, why it is never inside Kazma's own install, and how to choose or move it
---

# Your workspace: where Kazma keeps your projects

> This page is published at [kazma.ai/docs/your-workspace/](https://kazma.ai/docs/your-workspace/) ([Arabic](https://kazma.ai/ar/docs/your-workspace/)).

**Kazma's workspace is the folder where it creates and clones your projects.
It must be outside Kazma's own install.**

When you ask Kazma to write code, start a project or work on a repository,
its file, git and code tools work in one folder: the workspace. Kazma keeps
your projects together in one **projects folder**:

- A repository you clone (the Workspace page's **Switch Repo**, or
  `/ide repo clone owner/repo` in a chat) gets a folder of its own there.
- A project you create on the Workspace page (**Create Workspace**, with no
  path) gets a folder of its own there, and can start as a git repository.
- The project you work on now is the **active** one. The Workspace page lists
  the projects in the folder; **Open** makes another one active.

The default is `kazma-workspace` in your home folder: `~/kazma-workspace` on
Linux and macOS, `%USERPROFILE%\kazma-workspace` on Windows.

## Why never inside Kazma's install

Kazma's tools change files, run git and run tests in the workspace. In a
folder inside Kazma's install, they would change Kazma's own running code.
That happened once: on an install whose workspace was the install folder,
Kazma fixed a bug by editing its own source, ran its test suite there, and
the changed files stopped the next update. So Kazma refuses:

- a folder inside its install (the folder you installed or cloned Kazma into);
- a folder that holds its install (your whole home folder, when Kazma is in it);
- Kazma's data folder, a folder inside it, or a folder that holds it (its
  databases and secrets; on Windows it sits in the install folder).

Each refusal says why, in English and Arabic.

## Choosing it

Every way of installing Kazma asks once, with a default you can keep:

| How you install | Where you choose |
|---|---|
| `setup.cmd` / `setup.ps1` (Windows) | asked by `kazma setup install`; or `-WorkspaceFolder D:\Projects` |
| `./setup.sh` (Linux, macOS) | asked by `kazma setup install`; or `--workspace-folder ~/Projects` |
| The Windows installer | its **Your projects folder** page (**Browse** to change it) |
| `kazma setup install` | asked after the port; or `--workspace-folder FOLDER` (`-y` takes the default) |
| The setup guide (`/setup`) | its **Projects folder** step (**Change**) |

Later: **Workspace** page or **Settings → System → Projects folder**
(**Change**), or in a terminal:

```bash
kazma setup workspace                 # where it is now
kazma setup workspace ~/Projects      # keep another folder
kazma setup workspace --check D:\Work # can this folder be one?
```

The choice is the setting `workspace.home`. Running setup again, or an
upgrade with the Windows installer, keeps the folder you chose: it is never
asked again or replaced (`kazma setup workspace` changes it). The variable
`KAZMA_WORKSPACE_HOME` moves only the default. The container image uses
`/home/kazma/kazma-workspace`, which the compose files keep on a volume of
its own (`kazma_projects`).

With Spaces on, a space other than the owner's keeps its own folder: a
sandboxed space its own files folder, and a shared space the project folder
its admin chose when it was made. A shared space with no project folder
yet cannot clone or create a project until its admin chooses one.

## If your workspace is inside the install

An install from before this rule may have its workspace inside the install
folder. Kazma says so once when it starts (an alert in English and Arabic,
with the workspaces it found and where), and the Workspace page and
Settings → System show it with one button: **Move the workspace to …**.

The move keeps the projects folder, makes it the active workspace, and stops
listing the workspaces that were inside the install. **It never moves or
deletes a file**: what you had there stays where it was, and you can copy a
project into the projects folder yourself. `kazma setup workspace FOLDER`
does the same in a terminal.

Until you move it, Kazma keeps working there: your own files in that folder
are worked on as before, and only Kazma's own code (its packages, scripts,
tests, `.git` and `.venv`) is refused, as it is from every workspace (see
[Security and safety](./security-and-safety)). The alert asks you to move it
at every start.
