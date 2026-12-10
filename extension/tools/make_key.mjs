// Run once: prints the manifest "key" (base64 SPKI DER) and the derived extension id.
// The private key is generated in memory and deliberately never saved.
import { generateKeyPairSync, createHash } from "node:crypto";

const { publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const der = publicKey.export({ type: "spki", format: "der" });
const hex = createHash("sha256").update(der).digest("hex").slice(0, 32);
const id = [...hex].map((c) => String.fromCharCode(97 + parseInt(c, 16))).join("");
console.log(JSON.stringify({ key: der.toString("base64"), id }, null, 2));
