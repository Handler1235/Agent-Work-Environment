# Contributing

Use a small isolated Windows workspace for a bug report or regression test. Include the AWE version, runtime versions, whether the path used a direct provider, and the expected and observed behavior.

For usage reports, review the aggregate export before attaching it. Use synthetic inputs to show a problem and share the minimum scope needed to reproduce it. Preserve native request and result identity when working locally. A collector records observations and should never reissue a provider operation.

Test the portability and journal behavior in a clean install. State which optional providers and host conditions you actually tested. Use normal pull requests for changes.
