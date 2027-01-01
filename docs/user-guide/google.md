---
title: Using your Google account
summary: Connect your own Google account so the assistant can search your Drive, read your calendar and mail, and save files or events for you.
audience: user
order: 55
surfaces:
  - frontend/src/components/settings/GoogleDriveConnection.tsx
reviewed: 2026-12-04
---

{{appName}} can work with your Google Workspace using **your own** access. It sees only what you can already open in
Google, and nothing more. Which Google products are available depends on how your workspace is set up; your
administrator chooses them.

## Connect your Google account

1. Open **Settings** and find the Google account section.
2. Select **Connect Google** and sign in with your organisation's Google account, the same one you use here.
3. On Google's consent screen, leave the permissions ticked. If you untick one, that product stays off.

Back in **Settings** you see the account you connected and one line per Google product: **On**, or
**Not granted — reconnect to add**.

> [!NOTE]
> Personal Google accounts can't be connected, only your organisation's.

## Add a product you didn't grant

When a product shows **Not granted — reconnect to add**, or your administrator has switched on a new one, select
**Reconnect Google** and leave its permission ticked this time. You don't need to disconnect first.

If you ask the assistant for something your connection doesn't cover, it tells you which product is missing and links
to **Settings**.

## What the assistant can do with Google

Depending on the products your workspace has switched on:

- **Google Drive (read):** find, read and summarise files, with links to them, and bring a file into your documents
  (see below).
- **Google Drive (save files):** save a report or other result as a new file, copy a template, rename or move files it
  created. It can't change files it didn't create.
- **Google Calendar:** show what's coming up, find a time when people are free, create or change events, and accept
  or decline invitations.
- **Gmail (read):** search your mail and summarise threads. It can't send, delete or label mail.
- **Google Sheets:** make a new spreadsheet, read a spreadsheet's tabs and cells, and when you ask, fill in cells, add
  rows to a table, set formulas, insert rows or columns, add tabs and format cells. The **Sheets** tab on the workbench
  shows the cells as a grid and marks what it just changed. For an existing spreadsheet, give it the link. Making a new
  one needs Google Drive (save files) switched on too. It never changes who can edit or see a spreadsheet.

## Bring a Drive file into your documents

Reading a Drive file in chat gives the assistant its plain text for that answer only. To work with a file properly,
bring it into your documents: on a file in the Drive tab, select “Add to documents”, or ask, for example “add the Q1
plan from Drive to my documents”. {{appName}} then keeps a copy that works like an uploaded file: tables and headings are
kept, and you can open it, search it, cite it and add it to your own projects. Google Docs, Sheets and Slides come in as
Word, Excel and PowerPoint.

- **Where it goes:** a “Google Drive” folder in your files, arranged like your Drive. Files other people shared with you
  go under “Shared with me”, and shared drives keep their names. You can't rename that folder or move its files by hand:
  move or rename the file in Drive and the copy follows.
- **Staying up to date:** whenever you open the copy, use it in a chat or add it again, {{appName}} checks Drive (at most
  every few minutes). If the file changed, the copy is updated and the earlier version stays in its history. A blue dot
  in your files marks a copy updated since you last opened it.
- **Only you:** the copy is private to you. It can't be added to a project other people can see.
- **If you lose access:** when you can no longer open the file in Drive, or the owner turns off downloads, your copy
  stays and you can still read it. It's marked as a kept copy and stops updating. If you get access back, it links up
  again.
- **When Google asks first:** reading a file someone else owns may need your approval. Choose “Approve, and don't ask
  again for this file (90 days)” so later updates don't ask each time.

## Save a document to Drive

Select “Save to Drive” on a document, such as a report the assistant wrote or a file you uploaded, or ask, for example
“save this report to my Finance folder in Drive”. Pick a name, a folder and a kind:

- **A Word, Excel or PowerPoint file:** when you change the document here later, “Update in Drive” replaces the same
  file in Drive, and Drive keeps its earlier versions.
- **A Google Doc, Sheet or Slides file:** to keep editing it in Google. Google can't take updates to it from
  {{appName}}, so saving again makes a new copy, numbered “(2)”, “(3)” and so on.

{{appName}} only changes files it saved itself. Saving never changes the file a Drive copy came from: an edited copy is
saved as a new file next to the original. Files over 9 MB can't be saved from here.

Once saved, the document remembers its Drive file:

- Renaming the document renames the Drive file too.
- “Move in Drive…” in the document's menu moves the Drive file to another folder.
- “Move the Drive file to the bin” bins it in Drive. Google asks you to approve this first, and the document here stays.

### When you edit a copy from Drive

If you change a copy that came from Drive, for example by editing a passage, it stops updating from Drive so your edit
isn't replaced. It's marked as edited, and you can move and rename it. If the original changes in Drive afterwards, the
copy says so: “Use Drive's version” brings the original's latest version in. Your edit stays in the document's history.

## Approve a change Google asks about

Google decides which changes need your approval: for example inviting people from outside your organisation, writing to
a shared folder, or moving something to the bin. For those, nothing happens straight away. The assistant gives you a
link instead; open it, check exactly what will happen, and approve or cancel it there.

Changes to your own private files or events, such as saving a new file or adding an event with no guests, run straight
away because you asked for them, unless your administrator has set every change to need approval.

> [!TIP]
> If you approve too late, the request expires. Ask the assistant again and it prepares a fresh one.

### Stop Google asking about one file

Some approvals offer a second button, “Approve, and don't ask again for this file (90 days)”. Choose it for a spreadsheet or file the
assistant works on often, such as a shared tracker. Google then lets the assistant use that file without asking, for up
to 90 days, and asks again after that. It never applies to deleting, or to changes that involve people outside your
organisation.

Google doesn't let you take that choice back early, so {{appName}} lists every file you chose it for under
**Settings**, in **Files you've decided about**. Select **Block** next to a file to stop the assistant using it at all,
whatever Google remembers; **Unblock** lets it back. A block stays even if you disconnect Google.

## When Google's limits are close

Google allows each workspace a set number of requests a day for each product (5,000 by default for Drive,
Calendar, Gmail and Sheets), shared by everyone, plus a per-minute limit for each person. The day resets at midnight
Pacific time.

You'll rarely notice. When a product has used 80% of its day, a small amber note appears at the top of a chat's
**Activity** tab, and it turns red if the limit is reached. The assistant then tells you which limit it hit and when
to try again; nothing is changed. Administrators can select **?** in the same place to see each product's use today
and over the last week.

## Disconnect Google

Open **Settings** and select **Disconnect**. {{appName}} removes its access at Google and forgets the connection. If
Google doesn't confirm the removal, you get a link to your Google Account permissions to remove it yourself.

## Use it in a shared channel

In a group chat or shared channel, the assistant won't use your Google account, because everyone there could read the
answer. It offers to continue the conversation with you privately.
