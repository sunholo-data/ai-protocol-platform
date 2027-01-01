---
title: Working with documents
summary: Upload a document, check it's ready, open it beside the chat, ask about it or about a picture, video or audio clip, edit a passage, download, rename or delete it.
audience: user
order: 30
surfaces:
  - frontend/src/components/doc-browser/
  - frontend/src/components/document/
  - frontend/src/components/chat/InContextBadge.tsx
  - frontend/src/components/chat/SkillExamplesPicker.tsx
  - backend/adk/show_media.py
  - backend/adk/look_at_media.py
reviewed: 2026-11-26
---

Every document you upload is read once and kept in your library under **Files** in the sidebar, so you can come back to it in any chat. This page is about single documents; to upload or organise many at once, see [Working with folders](folders.md#upload-a-whole-folder).

## Upload a document

- **From the message box:** click **+** at its bottom left, choose **Upload a file** and pick one or more files.
- **By dragging:** on a computer, drop files anywhere on the chat.

Either way, the document opens beside the chat as soon as it's read, ready to ask about. To bring in a document you uploaded before, click **+** and choose **Add from your files**.

Supported types include PDF, Word, PowerPoint, Excel, OpenDocument, EPUB, email (EML, MBOX), HTML, Markdown, CSV and plain text. You can upload several files at once.

A file uploaded on its own goes into a folder named for the day, such as `Uploads 2026-10-16`. You can [move it](folders.md#move-documents-between-folders) afterwards.

> [!TIP]
> Uploading the same file into the same folder again replaces the old copy rather than adding a second one.

![The message box's + menu open above it, with Upload a file, Add from your files and Use a project.](img/documents/02-attach-a-document.png "Everything optional is under +.")

## Check a document is ready

{{appName}} reads each document before it can be used. The dot beside its name shows where it's up to:

- *Green*: read and ready.
- *Amber, pulsing*: still being read. A progress bar under the folder list counts how many are done.
- *Red*: it couldn't be read. The reason is shown under the name, for example a file that is damaged or password-protected.

For a red document, click **Retry** to read it again. If it fails again, the file itself is the problem: export it again from the program that made it.

Scanned documents can be read too. A PDF that is only pictures of its pages, such as a signed contract that was scanned, is read from those pictures. That takes longer than a document with selectable text, about a minute for 80 pages, so its dot stays amber a little longer.

![Project Phoenix with four documents: two green, Supplier shortlist amber, and Site survey red with the message The file is damaged or password-protected and a Retry button.](img/documents/03-parse-status.png "Ready, still reading, and could not be read.")

## Open a document

Click a document's name in the sidebar. It opens in the **Document** tab beside the chat, and a tab for it appears above the sidebar. Hover over a name to see a quick preview without opening it.

![The chat page with Kick-off meeting notes.docx open in the Document tab on the right: its headings, a list of decisions and a budget table. Above the message box the line reads Will process: Kick-off meeting notes.docx.](img/documents/05-document-open.png "A document open beside the chat.")

The document has two views:

- **Styled** shows it as it looks, with its fonts and layout.
- **Text** shows its plain structure: headings, lists and tables. This is what the assistant reads.

## Find a document you worked on recently

The three documents you used last are under **Files** in the sidebar. On a new chat with some skills, the Workbench's **Start** tab also shows **Pick up where you left off**: the documents you've worked with most recently, the ones you last discussed first.

- Click a document to open it in the **Document** tab and ask about it.
- Click **Continue** under it to go back to the conversation you last had about it.

In a [project](projects.md#chat-in-a-project), the same place shows the project's documents instead.

Every document is also in the sidebar: under **Files**, click **Browse all folders** and open its folder. The three you used last are listed under **Files** straight away. A document uploaded on its own is in that day's `Uploads` folder. When you open a document, **Conversations** at the bottom of the **Document** tab lists the chats that used it.

## Ask about a document

An open document is part of the conversation: above the message box you'll see **Will process:** and its name. Ask your question as normal, for example "Summarise the decisions" or "What's the contingency in the budget?".

Each open document has a checkbox on its tab:

- *Ticked*: the assistant reads it on your next message.
- *Unticked*: it stays open for you to look at, but the assistant leaves it out.

Close a tab with the **×** that appears when you hover over it. The document stays in your library.

![The document tab Kick-off meeting notes.docx with a ticked orange checkbox, a DOCX label and the file name.](img/documents/06-in-this-conversation.png "Ticked: the assistant reads it.")

## Pictures, video and audio

Upload pictures, video (`mp4`, `m4v`, `mov`, `webm`) and audio (`mp3`, `wav`, `m4a`, `ogg`, `flac`) the same way as any other document. They're kept in your library under **Files**.

- **To see one:** ask for it, for example "Show me the photos from the site visit" or "Play the recording of Tuesday's call". It appears in the reply, with a player for video and audio, and in a tab named Media in the workspace.
- **To ask about one:** open it or name it and ask as normal, for example "What does this photo show?" or "Summarise this voice note". The assistant looks at the picture itself, or listens to the clip and works from what was said and shown, rather than going by the file name.

> [!NOTE]
> The assistant can look at or listen to a file of up to 20 MB from your own library or the project you're chatting in.

## Edit a passage

You can ask for a change to one part of a document without regenerating the rest.

1. In the open document, select the text you want changed. A small box opens beside it.
2. Say what should change, for example "Make it shorter and clearer".
3. Click **Rewrite**.

Only the passage you selected is rewritten; everything else stays as it was. Each edit is saved as a new version, so you can go back (see the next section).

> [!NOTE]
> A scanned document can be read and searched, but not edited this way. Neither can a document with no readable text.

![A paragraph under Next steps is selected, and a box below it shows Editing: "The team agreed that the risk register will be updated before the end…", with Make it shorter and clearer typed in and a Rewrite button.](img/documents/07-edit-a-passage.png "Select, say what to change, Rewrite.")

## Download it or bring back an earlier version

Above an open document:

- **Download** saves the file to your computer.
- **History** lists earlier versions. The one you're looking at is marked *on screen*. Click an older version to bring it back. Nothing is lost: restoring adds a new version.
- **Formatting** restyles the document from a template, for example your organisation's letterhead.

![The document header with Formatting, History (open) and Download. Below, Version history lists Version 2 marked on screen and Version 1.](img/documents/08-download-and-history.png "Download, and the version history.")

## Rename a document

Each document has a **⋯** menu, with **Rename**, **Move to…**, **Add to project…** and **Delete**. It appears when you hover over the document in the sidebar.

1. Hover over the document and click **⋯**, then **Rename**.
2. Type the new name in place.
3. Press `Enter` to save, or `Esc` to cancel.

![The menu open on Supplier shortlist.xlsx in the sidebar: Rename, the folders it can move to, and Delete.](img/documents/11-rename-menu.png "Rename is in the ⋯ menu.")
![The document's name as a text box reading Supplier shortlist Q3, with the hint Enter / Esc beside it.](img/documents/12-rename-box.png "Type the new name, then press Enter.")

The document keeps its file type: if you leave the ending off, such as `.pdf`, it's added back for you. Two documents in the same folder can't share a name. If you pick a name that's taken, you'll see a message and the document keeps its old name.

## Delete a document

1. Hover over the document in the sidebar.
2. Click the bin icon, or click **⋯**, then **Delete**.
3. {{appName}} asks you to confirm, naming the document. Click **Delete** to remove it, or **Cancel** to keep it.

![The confirmation: Delete "Phoenix project brief.pdf"? This can't be undone, with Cancel and Delete.](img/documents/09-delete-confirm.png "Confirm before it goes.")

The document is removed from your library, from any project it was in, and from any folder search it was part of. This can't be undone.

## Documents the assistant creates for you

When you ask for a report, a letter or a summary as a document, the assistant saves it in the **Created** folder and opens it beside the chat. These documents carry a **Created** label. You can open, edit, download and ask about them like any other document.

![The Created folder expanded, showing Kick-off summary.md with a purple Created label.](img/documents/10-created-folder.png "Documents the assistant made.")
