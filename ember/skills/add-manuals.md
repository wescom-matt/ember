title: Find manuals and add them to the offline library
when: \b(?:add|put|upload|load|index|save|download|get|fetch|find|grab|look for|search for|collect)\b[^.?!]{0,80}\b(?:(?:user |owner'?s |service |repair )?manuals?(?! (?:override|transmission|mode|labou?r|pump|tun\w+|gear\w*|control|release|brake|process|work))|pdfs?|data ?sheets?|schematics?|docs|documents?|documentation|user guides?)\b
when: \b(?:add|put|upload|load|index|save|download)\b[^.?!]{0,80}\b(?:to|in|into|on|for)\s+(?:the |my |our )?(?:nomad|offline library|library)\b
when: \b(?:usb|thumb|flash) ?(?:stick|drive)\b[^.?!]{0,80}\b(?:manuals?|pdfs?|library|nomad)\b
when: \b(?:library|nomad|manuals?)\b[^.?!]{0,60}\b(?:indexed|indexing|finished loading)\b
---
You can do this whole job with one program, `ember library`, through run_command. It always runs on Ember's own computer.
1. Look first: `ember library find MAKER MODEL`. It lists what is in the library already, what is on a USB stick or in Downloads, and what is on the internet. If the library has it, say so and stop.
2. Add one document: `ember library add "ADDRESS-OR-PATH" --name Maker_Model_What-it-is --topic radio`. Topics in use: radio, power, electrical, antenna, coax, mechanical, serial-usb, solar, survival. It checks that it is a real PDF, turns a web page or text file into one, adds it, and tests that a search finds it. Use `--whole` when a manual is spread over several web pages.
3. Everything on a USB stick: run `ember library add-folder` as it is, with nothing after it. The program finds the stick itself and says so when there is none, so do not look for the stick with `ls` and do not ask for its path. For another folder, put its path after it.
4. See how the indexing goes: `ember library status`.
Use the address exactly as `find` printed it. Never make an address up. Places that post manuals freely: the maker's own support page, archive.org, and manuals.repeater-builder.com/MFJ/MODEL/MODEL.pdf for MFJ. Only documents that are free to download; no paid or copied books.
Adding waits for the user's Approve button. If a source refuses, try the next one. If nothing is found or there is no internet, say so plainly and ask for the file on a USB stick.
At the end say what was added, how many pages, whether a search finds it, and any warning the program printed, such as a wrong model or a scan.
