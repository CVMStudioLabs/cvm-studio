# CVM Studio

A Python and Tk desktop IDE for writing, running, simulating and debugging guest programs. For the one-click desktop installation, use the [CVM releases](https://github.com/CVMStudioLabs/cvm/releases). The installed distribution includes a tested copy of Studio.

## Run the independent client

Use a Python 3 installation with Tk and a trusted [SDK](https://github.com/CVMStudioLabs/cvm). Build the SDK in a sibling checkout, then launch this client from the root of this repository.

```sh
cmake -S ../cvm -B ../cvm/build -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
cmake --build ../cvm/build --parallel 4 --config Release
cmake --install ../cvm/build --config Release --prefix "$PWD/build/sdk"
python3 src/cvmstudio.py --sdk build/sdk --capabilities
python3 src/cvmstudio.py --sdk build/sdk
```

On Windows use Python from the same environment as Tk and an absolute installation prefix. The SDK location can also be set in CVM_SDK_ROOT. Keep the SDK directory intact. Project files cannot select a compiler executable.

## Verify an SDK

```sh
python3 src/cvmstudio.py --sdk build/sdk --self-test
python3 tests/studio/sdk.py build/sdk
```

The first command uses a display and covers C execution, debugging and simulation. On headless Linux use xvfb-run -a. The second tests mixed language projects and needs the manifest and BASIC compiler in a current SDK. The 0.1.0 SDK supports C only.

## Development

Make IDE changes here and link an SDK integration PR when updating the bundled snapshot. The SDK retains its offline copy so building an installer requires only one checkout. The initial import is from [SDK commit 181ff30](https://github.com/CVMStudioLabs/cvm/tree/181ff302740126300d06e7568b1b1df1e401e5b3). Keep shared project loading and the Windows compiler bridge compatible with the SDK.

[User manual](https://github.com/CVMStudioLabs/cvm/blob/master/docs/studio.md) · [MIT license](LICENSE)

## Hosted monitor

With an SDK that includes cvmmon, choose **Build → Hosted monitor**.
Open the Pico 2 thermometer first to select its OLED address. Choose
**Build & run** for a fresh installation, or **Build & debug** to start
paused. Use **Run** and **Debug** for an existing slot. The window displays
the simulated flash path, guest console and machine state. The peer uses
fixed simulated inputs. This workflow does not communicate over USB.

Test with `xvfb-run -a python3 tests/studio/monitor.py build/sdk` on Linux
or run the same Python test directly with a display. Older SDKs still
support normal builds and debugging without cvmmon.

## Pico 2 USB monitor

Use **Build → Pico 2 USB monitor** with the [Cortex-M33 firmware and first
boot guide](https://github.com/CVMStudioLabs/cvm/blob/master/docs/pico2.md).
Specify a serial device explicitly. Linux and macOS use Python's standard
library. For Windows source runs install pyserial 3.5. Use one terminal
or Studio at a time.

**Build & run** and **Build & debug** default to RAM. Uncheck the RAM option
to install a named image persistently. Run, Debug, Verify, Autorun and Delete
address installed names. Debug here steps VM instructions. Ordinary Studio
debugging and simulation continue to run on the desktop. Begin with Blink
on the bare board or oled_check with just the SSD1306.

For a Linux loopback test, build the SDK test-binaries target, then pass
the path to its bin/pico_peer as a second argument to tests/studio/monitor.py.
