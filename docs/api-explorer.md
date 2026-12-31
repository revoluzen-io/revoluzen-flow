# API Explorer

**Insights → API Explorer** lets you try an API before you build on it. You can send
one request, look at the reply, check it, and turn it into a connector.

You need developer rights to send a request and an administrator account to save a
connector. In the free edition, your own account has both.

## 1. Choose an endpoint

| Way | When to use it |
|---|---|
| Start from a known API | Stripe, GitHub, Slack, Twilio, Plaid or DigitalOcean. Flow loads the public specification and lists its endpoints. |
| Paste or upload a specification | You have an OpenAPI file (JSON or YAML) or a WSDL. |
| Load a WSDL by its address | The API is a SOAP service. If the WSDL needs a sign-in, choose it under **Authentication** first. |
| Type any address | You have no specification. |

### SOAP services

When you choose an operation, Flow fills in the address, the headers and the
message. Fill in the values below the message. A part marked optional is left out
when it has no value. You can edit the message, for example to add a security
header.

Flow supports WSDL 1.1 with SOAP 1.1 and 1.2. It does not support WSDL 2.0.

## 2. Try it

Fill in the sign-in, headers, parameters and body, then send. Flow sends **one**
request. It does not try again and it does not read more pages. It asks you to
confirm before it sends a POST, PUT, PATCH or DELETE.

The body can be JSON, XML, a form or plain text.

| Reply | What you see |
|---|---|
| JSON | A tree you can filter, a table and a list of the fields |
| XML | The text, a table of the rows and a list of the fields. Flow guesses which element is one row, and you can choose another. |
| SOAP error | The code and message in red, whatever the HTTP status |
| CSV | The text and a table |
| HTML | The source of the page. Flow never opens it. |
| Other files | What kind of file it is, and its size |

### Check the reply

On the **Tests** tab you can say what a correct reply looks like: the status, the
response time, a header, a value in the JSON or XML, or some text. Flow checks it
each time you send.

## 3. Make a connector

Open the **Connector** tab.

| Start from | Result |
|---|---|
| An OpenAPI specification | A connector you can save |
| An XML or SOAP request that worked | A connector you can save |
| A JSON reply | A draft of the fields. You cannot save it as a connector. |

A connector never contains your password or key. Those become fields on the step.
[Build your own connector](extend/build-a-connector.md) has the full steps.

Or choose **Create connection** to use the address in a normal REST connection. Flow
carries over the address and the sign-in method, but not your password. You enter
that again.

## Limits

- Sign-in can be none, Basic, Bearer, or an API key in a header or in the address.
  You cannot get an OAuth token here.
- Addresses inside your own network are blocked. To allow them, set
  `REVOLUZEN_FLOW_API_SOURCE_ALLOW_PRIVATE=1` on the server.
- Flow does not follow redirects, and you cannot turn off the TLS certificate check.
- A reply is shown up to 256 KB, and lists up to 100 items.
- Flow refuses XML that defines its own entities, because it can be used in attacks.
- Your sign-in and your requests stay on the page. They are gone when you close it.
- One good reply does not prove that the whole API works. Test paging and other
  endpoints too.
- There is no SOAP type on the Connections page. Use a connector you make here.

## Read next

- [Build your own connector](extend/build-a-connector.md)
- [Connector generator reference](connector-authoring.md)
- [Connections](user-guides/connections.md)
