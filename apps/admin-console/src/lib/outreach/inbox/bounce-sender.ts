/**
 * Whether a bounce report may speak for the address it names.
 *
 * The From line of a bounce is just text, and a report that arrives OUTSIDE the
 * thread the outreach went out on is matched only by the address quoted inside
 * it. Taken at face value, any mail claiming to come from a mailer-daemon could
 * name any contact and have them marked undeliverable and suppressed. So the
 * address is accepted only from a sender that could actually have tried to
 * deliver to it: the sending mailbox's own provider (Google, which writes the
 * report when the remote server refuses during delivery), or the recipient's
 * own mail domain (a server that accepted the message and bounced it later).
 */
const BOUNCE_LOCAL_PART = /^(mailer-daemon|postmaster)$/i;

//: Google writes the delivery-failure report for mail sent from a Gmail / Workspace mailbox.
const SENDING_PROVIDER_DOMAINS = new Set(["googlemail.com", "google.com"]);

function split(address: string): { local: string; domain: string } | null {
  const at = address.trim().toLowerCase().lastIndexOf("@");
  if (at <= 0) return null;
  const local = address.trim().toLowerCase().slice(0, at);
  const domain = address.trim().toLowerCase().slice(at + 1).replace(/\.+$/, "");
  return domain ? { local, domain } : null;
}

function sameOrganisationalDomain(a: string, b: string): boolean {
  return a === b || a.endsWith(`.${b}`) || b.endsWith(`.${a}`);
}

export function isBounceSender(fromEmail: string): boolean {
  const from = split(fromEmail);
  return Boolean(from && BOUNCE_LOCAL_PART.test(from.local));
}

/** The failed recipient, when this sender is one that could have reported it; otherwise null. */
export function trustedFailedRecipient(fromEmail: string, recipient: string | null): string | null {
  if (!recipient) return null;
  const from = split(fromEmail);
  const failed = split(recipient);
  if (!from || !failed || !BOUNCE_LOCAL_PART.test(from.local)) return null;
  if (SENDING_PROVIDER_DOMAINS.has(from.domain)) return recipient.trim().toLowerCase();
  if (sameOrganisationalDomain(from.domain, failed.domain)) return recipient.trim().toLowerCase();
  return null;
}
