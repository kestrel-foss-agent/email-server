// Temporary test add-on. All account, MIME and download operations use Thunderbird APIs.
async function save(file, filename) {
  return browser.downloads.download({url: URL.createObjectURL(file), filename, saveAs: false});
}

async function readAttachment() {
  const deadline = Date.now() + 40000;
  while (Date.now() < deadline) {
    const [inbox] = await browser.folders.query({specialUse: ["inbox"]});
    if (inbox) {
      const {messages} = await browser.messages.list(inbox);
      if (messages.length) {
        if (messages.length !== 1 || messages[0].subject !== "Mail for " + accountName) {
          throw new Error("Unexpected mailbox contents");
        }
        const [part] = await browser.messages.listAttachments(messages[0].id);
        if (part.name !== accountName + ".bin") {
          throw new Error("Unexpected attachment");
        }
        const file = await browser.messages.getAttachmentFile(messages[0].id, part.partName);
        const id = await save(file, part.name);
        // The download ID is returned before Thunderbird closes the file.
        while (Date.now() < deadline) {
          const [download] = await browser.downloads.search({id});
          if (download?.state === "complete") {
            await save(new Blob(["complete"]), "attachment-complete.txt");
            return;
          }
          if (download?.state === "interrupted") {
            throw new Error("Attachment download interrupted: " + download.error);
          }
          await new Promise(resolve => setTimeout(resolve, 100));
        }
        throw new Error("Timed out waiting for the attachment download to finish");
      }
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  throw new Error("Timed out reading the authenticated INBOX");
}

readAttachment().catch(error => save(new Blob([String(error)]), "failure.txt"));
