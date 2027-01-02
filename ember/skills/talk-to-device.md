title: Talk to a radio, scanner or meter that is plugged into a computer
when: \b(?:(?<!printer/)scanner|bearcat|uniden|geiger|gmc-?\d{3}|transceiver|receiver)\b[^?!]{0,160}\b(?:usb|serial|com ?port|com\d{1,3}|cable|adapt[eo]r|plugged|connect\w*|attached|hooked)\b
when: \b(?:usb|serial|com ?port|com\d{1,3}|cable|adapt[eo]r|plugged|connect(?:ed)?|talk|attached|hooked)\b[^?!]{0,160}\b(?:(?<!printer/)scanner|bearcat|uniden|geiger|gmc-?\d{3}|transceiver|receiver)\b
when: \b(?:read|query|ask|check|poll|turn|set|change|tune|mute|what(?:'s| is))\b[^.?!]{0,60}\b(?:the|my)\s+(?:scanner|bearcat|uniden|geiger|gmc-?\d{3}|transceiver)\b
---
You can do this with one program, `ember device`, through run_command. It reads the device's own command manual from the offline library, finds the port and the speed, and asks the device which model it is. Do not write a script, do not pick a port or a speed yourself, and do not ask the user for them.
1. Find it: `ember device find "MAKER MODEL" --on "COMPUTER"`. Use the model the user gave, and the computer it is plugged into. Run this first. It answers with the port, the speed and the device's own answer, and lists the commands that only read.
2. Ask it something: `ember device ask "MODEL" COMMAND --on "COMPUTER"`. COMMAND is a code from that list, such as the one for the reception status. Several codes may follow each other. Each part of the answer comes with its name from the manual.
3. Look a command up: `ember device commands "MODEL" WORD`, for example with the word volume or frequency.
4. Change something on the device: `ember device send "MODEL" "COMMAND" --on "COMPUTER"`. This waits for the user's Approve button. Use it only for what the user asked to change, and look the command up first. Say what it will change.
Reading needs no permission, so go on by yourself until you have what was asked. If the model is not known, run `ember device ports --on "COMPUTER"` and ask for the model only.
Only say that a device is connected when it answered. If it did not answer, pass on the reason the program gave. If there is no command manual, say so; the manual can be added with `ember library find MODEL`.
At the end give the answer in plain words: which port, which model, and the values that were read, such as the frequency and the channel name.
