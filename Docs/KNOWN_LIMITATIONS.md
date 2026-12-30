# Known limitations

- The CPU demo has one worker per database. Its credits measure completed strips. They do not estimate electricity, GPU time or provider charges.
- A cancelled job retains its completed strips and artifacts. Disk space is not automatically reclaimed.
- Optional engines require separate setup and appropriate rights to any models and inputs. This distribution includes no GPU certification.
- Human approvals need a configured external approval journal. Sample records cannot authorize production, supplier handoff or publication.
- Use fresh local storage. Private database migrations and external service credentials are outside this release.
