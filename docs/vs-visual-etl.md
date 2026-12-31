# Flow and other tools

No tool is best for everything. This page says which one we would look at first for
each kind of work, including when it is not Flow.

## Where Flow fits

Flow is a good choice when:

- your data comes from databases, files and APIs
- you need to join, clean and check it, then load it or make a report
- one computer is enough
- one person looks after it, without a data platform team
- the data must stay on your own computers

## When to look at another tool first

| If you mostly need | Look at |
|---|---|
| Copies of data from hundreds of SaaS products | Airbyte |
| To connect apps, such as "when a form is sent, add a contact" | n8n |
| Packages that live in SQL Server, with Visual Studio | SSIS |
| Events that flow all the time, at high volume | Apache NiFi |
| Work that runs fully inside a cloud warehouse | Matillion |
| A managed service in Azure | Azure Data Factory |
| Company-wide catalog, master data and governance | Informatica or Qlik Talend |
| Visual jobs that can run on Spark or Flink | Apache Hop |

## Questions that help you choose

1. **How much data is in one run?** If one computer can hold it on disk, Flow is
   likely to work. See [Scaling](scaling.md).
2. **How fast must it be?** Flow runs in batches. A delay of a minute or more is
   fine. Milliseconds are not possible.
3. **Which systems do you use?** Check [the connector list](connectors.md) before
   anything else.
4. **How many people will work in it?** The free edition has one account.
5. **Who will run it?** Flow is one program. Some of the others need several
   services, or a cloud account.

Products change. Check each tool's own website before you decide.

## Read next

- [Flow and Airbyte](vs-airbyte.md)
- [Flow and Talend Open Studio](vs-talend.md)
- [What Flow does, and what it does not](capability-matrix.md)
