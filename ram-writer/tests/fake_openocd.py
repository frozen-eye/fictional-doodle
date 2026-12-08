"""Subprocess fixture: emulate Tcl lifecycle and mailbox, never access USB."""
import json
import pathlib
import socket
import sys
import time

args = sys.argv[1:]
commands = [args[i+1] for i, value in enumerate(args[:-1]) if value == "-c"]
port = int(next(command.split()[1] for command in commands if command.startswith("tcl_port ")))
token = next(command.split()[2] for command in commands if command.startswith("set __ram_writer_session "))
config = pathlib.Path(args[args.index("-f")+1])
state = json.loads(config.read_text())

def save():
    config.write_text(json.dumps(state))

state["starts"] = state.get("starts", 0)+1
state.setdefault("sctlr", 0x30c5183d)
state.setdefault("events", [])
save()
if "exit" in state:
    raise SystemExit(state["exit"])
if state.get("no_listen"):
    while True:
        time.sleep(1)

mailbox = [0]*16
server = socket.socket()
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("127.0.0.1", port))
server.listen()

while True:
    peer, _ = server.accept()
    pending = b""
    with peer:
        while True:
            data = peer.recv(65536)
            if not data:
                break
            pending += data
            while b"\x1a" in pending:
                frame, pending = pending.split(b"\x1a", 1)
                text = frame.decode()
                if text == "shutdown":
                    state["events"].append([state["starts"], "shutdown"])
                    if state.get("restore_once"):
                        state["sctlr"] |= 0x1005
                        state["restore_once"] = False
                    if state.get("restore_always"):
                        state["sctlr"] |= 0x1005
                    save()
                    server.close()
                    raise SystemExit(0)
                prefix = "if {[catch {"
                assert text.startswith(prefix), text
                command = text[len(prefix):text.index("} __fw_result]")]
                compound = "; " in command
                state["events"].append([state["starts"], ("RPC: " if compound else "")+command])
                error, result = False, ""
                if command.startswith("halt; set __fw_mailbox "):
                    state["events"].append([state["starts"], "halt"])
                    result = " ".join(str(value) for value in mailbox)
                    if len(mailbox)==16 and mailbox[:2]==[0x525a4657,1] and mailbox[3]==1:
                        state["events"].append([state["starts"], "resume"])
                        mailbox[3]=2
                elif compound and command.startswith("write_memory "):
                    for part in command.split("; "):
                        state["events"].append([state["starts"], part])
                        if part == "resume":
                            mailbox[3]=2; mailbox[6]=0xc2351a
                        else:
                            address = int(part.split()[1],0)
                            values = [int(value) for value in part.split("{",1)[1].rstrip("}").split()]
                            if address == 0x0010d008: mailbox[2:6]=values
                            elif address == 0x0010d020: mailbox[8]=values[0]
                elif command == "version":
                    result = state.get("version", "Open On-Chip Debugger fake")
                elif command == "set __ram_writer_session":
                    result = state.get("token_override", token)
                elif command == "targets rzt2m.cpu0":
                    error = state.get("wrong_target", False)
                    result = "unknown target" if error else ""
                elif command == "halt":
                    if state.get("startup_halt_failures", 0):
                        state["startup_halt_failures"] -= 1
                        error, result = True, "target not yet examined"
                elif command.startswith("reg cpsr "):
                    pass
                elif command.startswith("dict get"):
                    result = hex(state.get("cpsr", 0x20000033))
                elif command.startswith("aarch64 mrc"):
                    reg = command.removeprefix("aarch64 mrc ")
                    values = {"15 0 0 0 0": 0x411fd133, "15 0 1 0 0": state["sctlr"],
                              "15 1 0 0 1": 0, "15 2 0 0 0": 0, "15 0 9 1 1": 0x00100003}
                    result = hex(values[reg])
                elif command.startswith("aarch64 mcr"):
                    if state.get("fail_prepare"):
                        error, result = True, "injected preparation failure"
                    elif command.startswith("aarch64 mcr 15 0 1 0 0 "):
                        state["sctlr"] = int(command.split()[-1], 0)
                elif command.startswith("write_memory "):
                    address = int(command.split()[1], 0)
                    if address == 0x0010d008:
                        words = [int(value) for value in command.split("{", 1)[1].rstrip("}").split()]
                        mailbox[2:6] = words
                elif command == "resume 0x102000":
                    mailbox = [0x525a4657, 1, 0, 0, 0, 0, 0, 0]+[0]*8
                    mailbox[9] = state.get("capabilities", 3)
                elif command == "resume":
                    mailbox[3] = 2
                    mailbox[6] = 0xc2351a
                elif command.startswith("read_memory "):
                    assert command == "read_memory 0x10d000 32 16", command
                    result = " ".join(str(value) for value in mailbox)
                else:
                    error, result = True, "unsupported command: " + command
                save()
                peer.sendall((("ERR:" if error else "OK:")+result+"\x1a").encode())
