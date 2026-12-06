from pathlib import Path, PurePosixPath
import io
import os, sys
import stat
import re
import zipfile
import requests
import subprocess
import shutil
import psutil

PROGRAMS_DIR = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "Programs")


def add(owner, repo, executable_path, executable_type="powershell", # type: ignore
        folder_path="/", requirements_path=None):
    # Add program from GitHub and optionally install Python packages

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(owner, str) or not owner.strip():
            return {"success": False, "error": "Invalid GitHub owner."}

        if not isinstance(repo, str) or not repo.strip():
            return {"success": False, "error": "Invalid repository name."}

        if not isinstance(executable_path, str) or not executable_path.strip():
            return {"success": False, "error": "Executable path cannot be empty."}

        if not isinstance(executable_type, str) or executable_type.lower() not in {
            "powershell", "python", "batch", "executable"
        }:
            return {"success": False, "error": "Invalid executable type."}

        if folder_path is not None and not isinstance(folder_path, str):
            return {"success": False, "error": "Folder path must be a string or None."}

        if requirements_path is not None:
            if not isinstance(requirements_path, str) or not requirements_path.strip():
                return {"success": False, "error": "Invalid requirements file path."}

            requirements_path = requirements_path.strip()

        owner = owner.strip()
        repo = repo.strip()
        executable_path = executable_path.strip()
        executable_type = executable_type.lower()

        if not re.fullmatch(r"[A-Za-z0-9-]+", owner):
            return {"success": False, "error": "Invalid GitHub owner."}

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {"success": False, "error": "Invalid repository name."}

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {"success": False, "error": "Program directory escapes PROGRAMS_DIR."}

        repository_dir = program_dir / "Repository"
        config_path = program_dir / "RUN.txt"

        program_dir.mkdir(parents=True, exist_ok=True)

        program_dir = program_dir.resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {"success": False, "error": "Program directory escapes PROGRAMS_DIR."}

        # --------------------------------------------------
        # 3. Validate executable path
        # --------------------------------------------------

        executable = Path(executable_path)

        if not executable.is_absolute():
            executable = repository_dir / executable

        executable = executable.resolve()

        try:
            executable.relative_to(repository_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Executable path must be inside Repository."
            }

        # --------------------------------------------------
        # 4. Validate folder path
        # --------------------------------------------------

        cleaned_folder = (folder_path or "").strip("/")

        if "\\" in cleaned_folder:
            return {"success": False, "error": "Invalid folder path."}

        if cleaned_folder:
            parts = cleaned_folder.split("/")

            if any(part in ("", ".", "..") for part in parts):
                return {"success": False, "error": "Invalid folder path."}

        # --------------------------------------------------
        # 5. Download repository
        # --------------------------------------------------

        zip_url = f"https://github.com/{owner}/{repo}/archive/refs/heads/main.zip"

        response = requests.get(zip_url, timeout=30)
        response.raise_for_status()

        root_prefix = f"{repo}-main/"
        target_prefix = (
            f"{root_prefix}{cleaned_folder}/"
            if cleaned_folder else root_prefix
        )

        # --------------------------------------------------
        # 6. Extract files safely
        # --------------------------------------------------

        repository_dir.mkdir(parents=True, exist_ok=True)
        repository_dir = repository_dir.resolve()

        try:
            repository_dir.relative_to(program_dir)
        except ValueError:
            return {"success": False, "error": "Repository directory escapes program directory."}

        extracted = 0

        with zipfile.ZipFile(io.BytesIO(response.content)) as zf:

            for member in zf.infolist():

                filename = member.filename

                if member.is_dir() or not filename.startswith(target_prefix):
                    continue

                if filename.startswith("/") or "\\" in filename:
                    return {
                        "success": False,
                        "error": f"Unsafe ZIP entry: {filename}"
                    }

                zip_path = PurePosixPath(filename)

                if any(part in ("", ".", "..") for part in zip_path.parts):
                    return {
                        "success": False,
                        "error": f"Unsafe ZIP entry: {filename}"
                    }

                mode = member.external_attr >> 16

                if stat.S_ISLNK(mode):
                    return {
                        "success": False,
                        "error": f"ZIP symbolic links are not allowed: {filename}"
                    }

                relative_path = filename[len(target_prefix):]

                if not relative_path:
                    continue

                dest_path = (repository_dir / relative_path).resolve()

                try:
                    dest_path.relative_to(repository_dir)
                except ValueError:
                    return {
                        "success": False,
                        "error": f"File extraction outside Repository is forbidden: {filename}"
                    }

                dest_path.parent.mkdir(parents=True, exist_ok=True)

                resolved_parent = dest_path.parent.resolve()

                try:
                    resolved_parent.relative_to(repository_dir)
                except ValueError:
                    return {
                        "success": False,
                        "error": f"Unsafe destination directory: {relative_path}"
                    }

                with zf.open(member) as source, open(dest_path, "wb") as target:
                    while chunk := source.read(1024 * 1024):
                        target.write(chunk)

                extracted += 1

        # --------------------------------------------------
        # 7. Ensure executable path is valid
        # --------------------------------------------------

        executable = executable.resolve()

        try:
            executable.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Executable path escaped program directory."
            }

        if not executable.exists() or not executable.is_file():
            return {
                "success": False,
                "error": "Executable path does not exist or is not a file."
            }

        executable_extensions = {
            "powershell": {".ps1"},
            "python": {".py"},
            "batch": {".bat", ".cmd"},
            "executable": {".exe"}
        }

        if executable.suffix.lower() not in executable_extensions[executable_type]:
            return {
                "success": False,
                "error": (
                    f"Executable file extension '{executable.suffix}' "
                    f"does not match type '{executable_type}'."
                )
            }

        # --------------------------------------------------
        # 8. Validate requirements file
        # --------------------------------------------------

        requirements = None

        if requirements_path:

            requirements = Path(requirements_path)

            if not requirements.is_absolute():
                requirements = repository_dir / requirements

            requirements = requirements.resolve()

            try:
                requirements.relative_to(program_dir)
            except ValueError:
                return {
                    "success": False,
                    "error": "Requirements file must be inside the program directory."
                }

            if not requirements.exists() or not requirements.is_file():
                return {
                    "success": False,
                    "error": "Requirements file does not exist or is not a file."
                }

            if requirements.suffix.lower() != ".txt":
                return {
                    "success": False,
                    "error": "Requirements file must have a .txt extension."
                }

            try:
                with open(requirements, "r", encoding="utf-8") as file:
                    file.read()
            except UnicodeDecodeError:
                return {
                    "success": False,
                    "error": "Requirements file contains invalid text encoding."
                }

        # --------------------------------------------------
        # 9. Install Python packages
        # --------------------------------------------------

        package_output = None

        if requirements:

            process = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "-r",
                    str(requirements)
                ],
                cwd=str(repository_dir),
                capture_output=True,
                text=True,
                timeout=600,
                shell=False
            )

            package_output = {
                "returncode": process.returncode,
                "stdout": process.stdout,
                "stderr": process.stderr
            }

            if process.returncode != 0:
                return {
                    "success": False,
                    "error": "Failed to install Python packages.",
                    "repo": repo,
                    "requirements": str(requirements),
                    **package_output
                }

        # --------------------------------------------------
        # 10. Write configuration
        # --------------------------------------------------

        config_path = config_path.resolve()

        try:
            config_path.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Configuration path escaped program directory."
            }

        with open(config_path, "w", encoding="utf-8") as config:
            config.write(
                f"OWNER: {owner}\n"
                f"REPO: {repo}\n"
                f"PATH: {executable_path}\n"
                f"TYPE: {executable_type}\n"
                f"FOLDER: {cleaned_folder}\n"
                f"REQUIREMENTS: {requirements_path or ''}"
            )

        # --------------------------------------------------
        # 11. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program added successfully.",
            "owner": owner,
            "repo": repo,
            "executable": str(executable),
            "type": executable_type,
            "extracted_files": extracted,
            "requirements": str(requirements) if requirements else None,
            "packages_installed": requirements is not None,
            "package_output": package_output
        }

    # ------------------------------------------------------
    # 12. Catch errors instead of crashing
    # ------------------------------------------------------

    except requests.exceptions.Timeout:
        return {"success": False, "error": "GitHub request timed out."}

    except requests.exceptions.HTTPError as e:
        return {"success": False, "error": f"GitHub HTTP error: {e}"}

    except requests.exceptions.RequestException as e:
        return {"success": False, "error": f"GitHub request failed: {e}"}

    except zipfile.BadZipFile:
        return {"success": False, "error": "Downloaded file is not a valid ZIP archive."}

    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Python package installation timed out."}

    except PermissionError as e:
        return {"success": False, "error": f"Permission denied: {e}"}

    except UnicodeDecodeError:
        return {"success": False, "error": "Requirements file contains invalid text encoding."}

    except OSError as e:
        return {"success": False, "error": f"Filesystem error: {e}"}

    except Exception as e:
        return {"success": False, "error": f"Unexpected error: {e}"}

def del_(repo):
    # Delete program

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {"success": False, "error": "Invalid repository name."}

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {"success": False, "error": "Invalid repository name."}

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        # Ensure program directory is inside PROGRAMS_DIR
        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        # Prevent deletion of PROGRAMS_DIR itself
        if program_dir == base_dir:
            return {
                "success": False,
                "error": "Cannot delete PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 3. Check program existence
        # --------------------------------------------------

        if not program_dir.exists():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        if not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program path is not a directory."
            }

        # --------------------------------------------------
        # 4. Resolve and validate directory again
        # --------------------------------------------------

        program_dir = program_dir.resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escaped PROGRAMS_DIR."
            }

        if program_dir == base_dir:
            return {
                "success": False,
                "error": "Cannot delete PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 5. Delete program directory
        # --------------------------------------------------

        shutil.rmtree(program_dir)

        # --------------------------------------------------
        # 6. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program deleted successfully.",
            "repo": repo,
            "deleted_directory": str(program_dir)
        }

    # ------------------------------------------------------
    # 7. Catch errors instead of crashing
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def upd(repo):
    # Update program

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        # --------------------------------------------------
        # 2. Read existing configuration
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        config_path = program_dir / "RUN.txt"

        if not config_path.is_file():
            return {
                "success": False,
                "error": "Program configuration does not exist."
            }

        settings = {}

        with open(config_path, "r", encoding="utf-8") as config:
            for line in config:
                if ":" in line:
                    key, value = line.split(":", 1)
                    settings[key.strip().upper()] = value.strip()

        owner = settings.get("OWNER")
        executable_path = settings.get("PATH")
        executable_type = settings.get("TYPE")
        folder_path = settings.get("FOLDER", "/")
        requirements_path = settings.get("REQUIREMENTS", "")

        if not all([owner, executable_path, executable_type]):
            return {
                "success": False,
                "error": "Invalid program configuration."
            }

        # --------------------------------------------------
        # 3. Delete existing program
        # --------------------------------------------------

        deletion = del_(repo)

        if not deletion["success"]:
            return deletion

        # --------------------------------------------------
        # 4. Reinstall program
        # --------------------------------------------------

        installation = add(
            owner=owner,
            repo=repo,
            executable_path=executable_path,
            executable_type=executable_type, # type: ignore
            folder_path=folder_path,
            requirements_path=requirements_path
        )

        if not installation["success"]:
            return {
                "success": False,
                "error": "Program deleted, but reinstallation failed.",
                "details": installation
            }

        # --------------------------------------------------
        # 5. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program updated successfully.",
            "owner": owner,
            "repo": repo,
            "executable": installation["executable"],
            "type": installation["type"],
            "extracted_files": installation["extracted_files"],
            "requirements": installation["requirements"],
            "packages_installed": installation["packages_installed"],
            "package_output": installation["package_output"]
        }

    # ------------------------------------------------------
    # 6. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def run(repo, silent=True):
    # Run program

    silent = str(silent).lower() == "true" # type: ignore

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {"success": False, "error": "Invalid repository name."}

        if not isinstance(silent, bool):
            return {"success": False, "error": "Silent must be a boolean."}

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {"success": False, "error": "Invalid repository name."}

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        if not program_dir.exists() or not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        # --------------------------------------------------
        # 3. Read configuration
        # --------------------------------------------------

        config_path = program_dir / "RUN.txt"

        if not config_path.is_file():
            return {
                "success": False,
                "error": "Program configuration does not exist."
            }

        settings = {}

        with open(config_path, "r", encoding="utf-8") as config:
            for line in config:
                if ":" in line:
                    key, value = line.split(":", 1)
                    settings[key.strip().upper()] = value.strip()

        executable_path = settings.get("PATH")
        executable_type = settings.get("TYPE")

        if not executable_path or not executable_type:
            return {
                "success": False,
                "error": "Invalid program configuration."
            }

        executable_type = executable_type.lower()

        # --------------------------------------------------
        # 4. Validate executable type
        # --------------------------------------------------

        executable_extensions = {
            "powershell": {".ps1"},
            "python": {".py"},
            "batch": {".bat", ".cmd"},
            "executable": {".exe"}
        }

        if executable_type not in executable_extensions:
            return {
                "success": False,
                "error": "Invalid executable type."
            }

        # --------------------------------------------------
        # 5. Resolve executable path
        # --------------------------------------------------

        executable = Path(executable_path)

        if not executable.is_absolute():
            executable = program_dir / "Repository" / executable

        executable = executable.resolve()

        try:
            executable.relative_to(program_dir / "Repository")
        except ValueError:
            return {
                "success": False,
                "error": "Executable path escapes repository directory."
            }

        if not executable.exists() or not executable.is_file():
            return {
                "success": False,
                "error": "Executable does not exist or is not a file."
            }

        if executable.suffix.lower() not in executable_extensions[executable_type]:
            return {
                "success": False,
                "error": "Executable extension does not match its configured type."
            }

        # --------------------------------------------------
        # 6. Construct command
        # --------------------------------------------------

        creation_flags = 0
        startupinfo = None
        popen_options = {}

        if executable_type == "powershell":

            if sys.platform != "win32":
                return {
                    "success": False,
                    "error": "PowerShell execution requires Windows."
                }

            command = [
                "powershell.exe",
                "-NoProfile",
                "-File",
                str(executable)
            ]

        elif executable_type == "python":

            command = [
                sys.executable,
                str(executable)
            ]

        elif executable_type == "batch":

            if sys.platform != "win32":
                return {
                    "success": False,
                    "error": "Batch execution requires Windows."
                }

            command = [
                os.environ.get("COMSPEC", "cmd.exe"),
                "/c",
                str(executable)
            ]

        elif executable_type == "executable":

            command = [
                str(executable)
            ]

        # --------------------------------------------------
        # 7. Configure execution mode
        # --------------------------------------------------

        if silent:

            popen_options.update({
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL
            })

            if sys.platform == "win32":

                creation_flags = (
                    subprocess.DETACHED_PROCESS |
                    subprocess.CREATE_NEW_PROCESS_GROUP
                )

                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

            else:

                popen_options["start_new_session"] = True

        else:

            if sys.platform == "win32":

                creation_flags = subprocess.CREATE_NEW_CONSOLE

            else:

                popen_options.update({
                    "stdin": None,
                    "stdout": None,
                    "stderr": None
                })

        # --------------------------------------------------
        # 8. Start process
        # --------------------------------------------------

        process = subprocess.Popen(
            command,  # type: ignore
            cwd=str(program_dir),
            shell=False,
            creationflags=creation_flags,
            startupinfo=startupinfo,
            **popen_options
        )

        # --------------------------------------------------
        # 9. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program started successfully.",
            "repo": repo,
            "executable": str(executable),
            "type": executable_type,
            "pid": process.pid,
            "silent": silent,
            "mode": "background" if silent else "terminal"
        }

    # ------------------------------------------------------
    # 10. Catch errors
    # ------------------------------------------------------

    except FileNotFoundError as e:
        return {
            "success": False,
            "error": f"Required executable or interpreter not found: {e}"
        }

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Process execution failed: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def stp(repo):
    # Stop program

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {"success": False, "error": "Invalid repository name."}

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {"success": False, "error": "Invalid repository name."}

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        if not program_dir.exists() or not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        # --------------------------------------------------
        # 3. Resolve and validate program directory
        # --------------------------------------------------

        program_dir = program_dir.resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escaped PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 4. Find matching processes
        # --------------------------------------------------

        matching_processes = []

        for process in psutil.process_iter(
            ["pid", "name", "cmdline", "cwd"]
        ):

            try:
                process_info = process.info

                cwd = process_info.get("cwd")

                if not cwd:
                    continue

                process_dir = Path(cwd).resolve()

                if process_dir == program_dir:
                    matching_processes.append(process)

            except (
                psutil.NoSuchProcess,
                psutil.AccessDenied,
                psutil.ZombieProcess,
                OSError
            ):
                continue

        # --------------------------------------------------
        # 5. Check running instances
        # --------------------------------------------------

        if not matching_processes:
            return {
                "success": True,
                "message": "No running instances were found.",
                "repo": repo,
                "stopped": 0,
                "pids": []
            }

        # --------------------------------------------------
        # 6. Terminate matching processes
        # --------------------------------------------------

        stopped = []
        failed = []

        for process in matching_processes:

            try:
                process.terminate()
                stopped.append(process)

            except psutil.NoSuchProcess:
                continue

            except psutil.AccessDenied:
                failed.append(process.pid)

        # --------------------------------------------------
        # 7. Wait for termination
        # --------------------------------------------------

        _, alive = psutil.wait_procs(
            stopped,
            timeout=5
        )

        # Force-kill processes that did not terminate
        for process in alive:

            try:
                process.kill()

            except psutil.NoSuchProcess:
                continue

            except psutil.AccessDenied:
                failed.append(process.pid)

        # Wait for force-killed processes
        if alive:
            psutil.wait_procs(alive, timeout=3)

        # --------------------------------------------------
        # 8. Success
        # --------------------------------------------------

        terminated_pids = [
            process.pid
            for process in stopped
            if not process.is_running()
        ]

        remaining_pids = [
            process.pid
            for process in stopped
            if process.is_running()
        ]

        failed.extend(remaining_pids)

        return {
            "success": len(failed) == 0,
            "message": (
                "All program instances stopped successfully."
                if not failed
                else "Some program instances could not be stopped."
            ),
            "repo": repo,
            "stopped": len(terminated_pids),
            "pids": terminated_pids,
            "failed": list(set(failed))
        }

    # ------------------------------------------------------
    # 9. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Process termination failed: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def rst(repo, silent=True):
    # Restart program

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        # --------------------------------------------------
        # 2. Stop existing instances
        # --------------------------------------------------

        stopping = stp(repo)

        if not stopping["success"]:
            return {
                "success": False,
                "error": "Failed to stop existing program instances.",
                "details": stopping
            }

        # --------------------------------------------------
        # 3. Start program
        # --------------------------------------------------

        starting = run(repo, silent)

        if not starting["success"]:
            return {
                "success": False,
                "error": "Program stopped, but restarting failed.",
                "details": starting
            }

        # --------------------------------------------------
        # 4. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program restarted successfully.",
            "repo": repo,
            "stopped": stopping["stopped"],
            "stopped_pids": stopping["pids"],
            "executable": starting["executable"],
            "type": starting["type"],
            "pid": starting["pid"],
            "silent": starting["silent"],
            "mode": starting["mode"]
        }

    # ------------------------------------------------------
    # 5. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Process restart failed: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def mod(owner, repo, executable_path, executable_type="powershell", folder_path="/"):
    # Modify program configuration without reinstalling
    # Preserve existing requirements and other settings

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(owner, str) or not owner.strip():
            return {"success": False, "error": "Invalid GitHub owner."}

        if not isinstance(repo, str) or not repo.strip():
            return {"success": False, "error": "Invalid repository name."}

        if not isinstance(executable_path, str) or not executable_path.strip():
            return {"success": False, "error": "Executable path cannot be empty."}

        if not isinstance(executable_type, str) or executable_type.lower() not in {
            "powershell", "python", "batch", "executable"
        }:
            return {"success": False, "error": "Invalid executable type."}

        if folder_path is not None and not isinstance(folder_path, str):
            return {"success": False, "error": "Folder path must be a string or None."}

        owner = owner.strip()
        repo = repo.strip()
        executable_path = executable_path.strip()
        executable_type = executable_type.lower()

        if not re.fullmatch(r"[A-Za-z0-9-]+", owner):
            return {"success": False, "error": "Invalid GitHub owner."}

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {"success": False, "error": "Invalid repository name."}

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        if not program_dir.exists() or not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        program_dir = program_dir.resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escaped PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 3. Validate folder path
        # --------------------------------------------------

        cleaned_folder = (folder_path or "").strip("/")

        if "\\" in cleaned_folder:
            return {"success": False, "error": "Invalid folder path."}

        if cleaned_folder:
            parts = cleaned_folder.split("/")

            if any(part in ("", ".", "..") for part in parts):
                return {"success": False, "error": "Invalid folder path."}

        # --------------------------------------------------
        # 4. Validate repository directory
        # --------------------------------------------------

        repository_dir = (program_dir / "Repository").resolve()

        try:
            repository_dir.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Repository directory escapes program directory."
            }

        # --------------------------------------------------
        # 5. Validate executable path
        # --------------------------------------------------

        executable = Path(executable_path)

        if not executable.is_absolute():
            executable = repository_dir / executable

        executable = executable.resolve()

        try:
            executable.relative_to(repository_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Executable path must be inside the repository directory."
            }

        # --------------------------------------------------
        # 6. Verify executable exists
        # --------------------------------------------------

        if not executable.exists() or not executable.is_file():
            return {
                "success": False,
                "error": "Executable path does not exist or is not a file."
            }

        executable_extensions = {
            "powershell": {".ps1"},
            "python": {".py"},
            "batch": {".bat", ".cmd"},
            "executable": {".exe"}
        }

        if executable.suffix.lower() not in executable_extensions[executable_type]:
            return {
                "success": False,
                "error": (
                    f"Executable file extension '{executable.suffix}' "
                    f"does not match type '{executable_type}'."
                )
            }

        # --------------------------------------------------
        # 7. Validate configuration path
        # --------------------------------------------------

        config_path = program_dir / "RUN.txt"

        if not config_path.is_file():
            return {
                "success": False,
                "error": "Program configuration does not exist."
            }

        config_path = config_path.resolve()

        try:
            config_path.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Configuration path escaped program directory."
            }

        # --------------------------------------------------
        # 8. Read existing configuration
        # --------------------------------------------------

        settings = {}

        with open(config_path, "r", encoding="utf-8") as config:
            for line in config:

                if ":" not in line:
                    continue

                key, value = line.split(":", 1)

                settings[key.strip().upper()] = value.strip()

        # Preserve existing requirements
        requirements_path = settings.get("REQUIREMENTS", "")

        # --------------------------------------------------
        # 9. Update configuration
        # --------------------------------------------------

        settings.update({
            "OWNER": owner,
            "REPO": repo,
            "PATH": executable_path,
            "TYPE": executable_type,
            "FOLDER": cleaned_folder,
            "REQUIREMENTS": requirements_path
        })

        with open(config_path, "w", encoding="utf-8") as config:

            for key, value in settings.items():
                config.write(f"{key}: {value}\n")

        # --------------------------------------------------
        # 10. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program configuration modified successfully.",
            "owner": owner,
            "repo": repo,
            "executable": str(executable),
            "type": executable_type,
            "folder": cleaned_folder,
            "requirements": requirements_path or None
        }

    # --------------------------------------------------
    # 11. Catch errors
    # --------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def lst():
    # List all programs

    try:
        # --------------------------------------------------
        # 1. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()

        # --------------------------------------------------
        # 2. Check PROGRAMS_DIR existence
        # --------------------------------------------------

        if not base_dir.exists():
            return {
                "success": True,
                "message": "No programs have been installed.",
                "count": 0,
                "programs": []
            }

        if not base_dir.is_dir():
            return {
                "success": False,
                "error": "PROGRAMS_DIR is not a directory."
            }

        # --------------------------------------------------
        # 3. Find installed programs
        # --------------------------------------------------

        programs = []

        for program_dir in base_dir.iterdir():

            # Only include directories
            if not program_dir.is_dir():
                continue

            # Resolve and validate directory
            resolved_dir = program_dir.resolve()

            try:
                resolved_dir.relative_to(base_dir)
            except ValueError:
                continue

            # Add repository name
            programs.append(program_dir.name)

        # --------------------------------------------------
        # 4. Sort program names
        # --------------------------------------------------

        programs.sort(key=str.lower)

        # --------------------------------------------------
        # 5. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": (
                "Programs retrieved successfully."
                if programs
                else "No programs have been installed."
            ),
            "count": len(programs),
            "programs": programs
        }

    # ------------------------------------------------------
    # 6. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def ifo(repo=None):
    # Get program information, status, and performance metrics

    try:
        # --------------------------------------------------
        # 1. Validate input
        # --------------------------------------------------

        if repo is not None:

            if not isinstance(repo, str) or not repo.strip():
                return {
                    "success": False,
                    "error": "Invalid repository name."
                }

            repo = repo.strip()

            if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
                return {
                    "success": False,
                    "error": "Invalid repository name."
                }

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()

        if not base_dir.exists():
            return {
                "success": True,
                "message": "No programs have been installed.",
                "count": 0,
                "programs": []
            }

        if not base_dir.is_dir():
            return {
                "success": False,
                "error": "PROGRAMS_DIR is not a directory."
            }

        # --------------------------------------------------
        # 3. Find programs using lst()
        # --------------------------------------------------

        if repo is not None:

            program_names = [repo]

        else:

            listing = lst()

            if not listing["success"]:
                return listing

            program_names = listing["programs"]

            if not program_names:
                return {
                    "success": True,
                    "message": "No programs have been installed.",
                    "count": 0,
                    "programs": []
                }

        programs = []

        # --------------------------------------------------
        # 4. Inspect each program
        # --------------------------------------------------

        for program_name in program_names:

            program_dir = (base_dir / program_name).resolve()

            try:
                program_dir.relative_to(base_dir)
            except ValueError:
                continue

            if not program_dir.exists() or not program_dir.is_dir():

                if repo is not None:
                    return {
                        "success": False,
                        "error": "Program does not exist."
                    }

                continue

            repository_dir = program_dir / "Repository"
            config_path = program_dir / "RUN.txt"

            # --------------------------------------------------
            # 5. Read RUN.txt
            # --------------------------------------------------

            if not config_path.is_file():

                if repo is not None:
                    return {
                        "success": False,
                        "error": "Program configuration does not exist."
                    }

                programs.append({
                    "success": False,
                    "repo": program_name,
                    "status": "unknown",
                    "error": "Program configuration does not exist."
                })

                continue

            settings = {}

            with open(config_path, "r", encoding="utf-8") as config:

                for line in config:

                    if ":" not in line:
                        continue

                    key, value = line.split(":", 1)

                    settings[key.strip().upper()] = value.strip()

            owner = settings.get("OWNER")
            configured_repo = settings.get("REPO")
            executable_path = settings.get("PATH")
            executable_type = settings.get("TYPE")
            folder_path = settings.get("FOLDER", "")

            # --------------------------------------------------
            # 6. Validate configuration
            # --------------------------------------------------

            configuration_valid = all([
                owner,
                configured_repo,
                executable_path,
                executable_type
            ])

            executable = None
            executable_exists = False

            if configuration_valid:

                executable_type = executable_type.lower() # type: ignore

                executable = Path(executable_path) # type: ignore

                if not executable.is_absolute():
                    executable = repository_dir / executable

                executable = executable.resolve()

                executable_extensions = {
                    "powershell": {".ps1"},
                    "python": {".py"},
                    "batch": {".bat", ".cmd"},
                    "executable": {".exe"}
                }

                try:

                    executable.relative_to(repository_dir.resolve())

                    configuration_valid = (
                        executable_type in executable_extensions
                        and executable.suffix.lower()
                        in executable_extensions.get(executable_type, set())
                    )

                    executable_exists = (
                        executable.exists()
                        and executable.is_file()
                    )

                except ValueError:

                    configuration_valid = False

            # --------------------------------------------------
            # 7. Find running processes
            # --------------------------------------------------

            matching_processes = []
            inaccessible_processes = 0

            for process in psutil.process_iter(
                ["pid", "name", "cmdline", "cwd", "create_time"]
            ):

                try:

                    process_info = process.info
                    cwd = process_info.get("cwd")

                    if not cwd:
                        continue

                    process_dir = Path(cwd).resolve()

                    if process_dir == program_dir:
                        matching_processes.append(process)

                except (
                    psutil.NoSuchProcess,
                    psutil.ZombieProcess
                ):
                    continue

                except (
                    psutil.AccessDenied,
                    OSError
                ):
                    inaccessible_processes += 1

            # --------------------------------------------------
            # 8. Collect performance metrics
            # --------------------------------------------------

            process_details = []

            total_cpu = 0.0
            total_memory = 0
            total_memory_percent = 0.0

            for process in matching_processes:

                try:

                    cpu = process.cpu_percent(interval=None)

                    memory = process.memory_info()

                    memory_percent = process.memory_percent()

                    create_time = process.create_time()

                    uptime_seconds = max(
                        0,
                        __import__("time").time() - create_time
                    )

                    process_details.append({

                        "pid": process.pid,

                        "name": process.name(),

                        "cpu_percent": round(cpu, 2),

                        "memory": {
                            "bytes": memory.rss,
                            "mb": round(
                                memory.rss / (1024 ** 2),
                                2
                            ),
                            "percent": round(memory_percent, 2)
                        },

                        "create_time": create_time,

                        "uptime_seconds": round(
                            uptime_seconds,
                            2
                        )

                    })

                    total_cpu += cpu
                    total_memory += memory.rss
                    total_memory_percent += memory_percent

                except (
                    psutil.NoSuchProcess,
                    psutil.ZombieProcess
                ):
                    continue

                except psutil.AccessDenied:
                    inaccessible_processes += 1

            # --------------------------------------------------
            # 9. Calculate installation information
            # --------------------------------------------------

            installed_files = 0
            installation_size = 0

            if repository_dir.is_dir():

                for root, dirs, files in os.walk(repository_dir):

                    # Ignore symbolic-link directories
                    dirs[:] = [
                        directory
                        for directory in dirs
                        if not os.path.islink(
                            os.path.join(root, directory)
                        )
                    ]

                    for filename in files:

                        file_path = os.path.join(root, filename)

                        try:

                            if os.path.islink(file_path):
                                continue

                            installed_files += 1

                            installation_size += os.path.getsize(
                                file_path
                            )

                        except OSError:
                            continue

            # --------------------------------------------------
            # 10. Determine program status
            # --------------------------------------------------

            running_count = len(process_details)

            if running_count > 0:
                status = "on"

            elif inaccessible_processes > 0:
                status = "unknown"

            else:
                status = "off"

            # --------------------------------------------------
            # 11. Construct program information
            # --------------------------------------------------

            program_info = {

                "success": True,

                "repo": program_name,

                "status": status,

                "running_instances": running_count,

                "processes": process_details,

                "performance": {

                    "cpu_percent": round(total_cpu, 2),

                    "memory": {
                        "bytes": total_memory,
                        "mb": round(
                            total_memory / (1024 ** 2),
                            2
                        ),
                        "percent": round(
                            total_memory_percent,
                            2
                        )
                    }

                },

                "github": {

                    "owner": owner,

                    "repo": configured_repo,

                    "url": (
                        f"https://github.com/{owner}/{configured_repo}"
                        if owner and configured_repo
                        else None
                    )

                },

                "executable": {

                    "path": (
                        str(executable)
                        if executable
                        else executable_path
                    ),

                    "type": executable_type,

                    "exists": executable_exists

                },

                "installation": {

                    "directory": str(program_dir),

                    "repository_directory": str(repository_dir),

                    "repository_exists": repository_dir.is_dir(),

                    "files": installed_files,

                    "size": {
                        "bytes": installation_size,
                        "mb": round(
                            installation_size / (1024 ** 2),
                            2
                        )
                    }

                },

                "configuration": {

                    "valid": configuration_valid,

                    "path": str(config_path),

                    "folder": folder_path,

                    "settings": settings

                },

                "system": {

                    "platform": sys.platform,

                    "python_version": sys.version.split()[0],

                    "inaccessible_processes": inaccessible_processes

                }

            }

            programs.append(program_info)

        # --------------------------------------------------
        # 12. Return results
        # --------------------------------------------------

        if repo is not None:

            if not programs:
                return {
                    "success": False,
                    "error": "Unable to retrieve program information."
                }

            return programs[0]

        return {

            "success": True,

            "message": "Program information retrieved successfully.",

            "count": len(programs),

            "programs": programs

        }

    # ------------------------------------------------------
    # 13. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def sms(repo):
    # Remove Mark of the Web from program so it runs without triggering SmartScreen

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        if not program_dir.exists() or not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        program_dir = program_dir.resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escaped PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 3. Read configuration
        # --------------------------------------------------

        config_path = program_dir / "RUN.txt"

        if not config_path.is_file():
            return {
                "success": False,
                "error": "Program configuration does not exist."
            }

        settings = {}

        with open(config_path, "r", encoding="utf-8") as config:
            for line in config:

                if ":" not in line:
                    continue

                key, value = line.split(":", 1)
                settings[key.strip().upper()] = value.strip()

        executable_path = settings.get("PATH")
        executable_type = settings.get("TYPE")

        if not executable_path or not executable_type:
            return {
                "success": False,
                "error": "Invalid program configuration."
            }

        executable_type = executable_type.lower()

        # --------------------------------------------------
        # 4. Validate executable type
        # --------------------------------------------------

        executable_extensions = {
            "powershell": {".ps1"},
            "python": {".py"},
            "batch": {".bat", ".cmd"},
            "executable": {".exe"}
        }

        if executable_type not in executable_extensions:
            return {
                "success": False,
                "error": "Invalid executable type."
            }

        if sys.platform != "win32":
            return {
                "success": False,
                "error": "Unblock-File functionality requires Windows."
            }

        # --------------------------------------------------
        # 5. Resolve executable path
        # --------------------------------------------------

        repository_dir = (program_dir / "Repository").resolve()

        try:
            repository_dir.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Repository directory escapes program directory."
            }

        executable = Path(executable_path)

        if not executable.is_absolute():
            executable = repository_dir / executable

        executable = executable.resolve()

        try:
            executable.relative_to(repository_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Executable path escapes repository directory."
            }

        # --------------------------------------------------
        # 6. Verify executable
        # --------------------------------------------------

        if not executable.exists() or not executable.is_file():
            return {
                "success": False,
                "error": "Executable does not exist or is not a file."
            }

        if executable.suffix.lower() not in executable_extensions[executable_type]:
            return {
                "success": False,
                "error": "Executable extension does not match its configured type."
            }

        # --------------------------------------------------
        # 7. Remove Mark of the Web
        # --------------------------------------------------

        zone_identifier = str(executable) + ":Zone.Identifier"

        try:
            os.remove(zone_identifier)

            unblocked = True

        except FileNotFoundError:

            unblocked = False

        # --------------------------------------------------
        # 8. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": (
                "Program executable unblocked successfully."
                if unblocked
                else "Program executable was already unblocked."
            ),
            "repo": repo,
            "executable": str(executable),
            "type": executable_type,
            "unblocked": unblocked
        }

    # ------------------------------------------------------
    # 9. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def pst(repo, silent, state=None):
    # Toggle or set program persistence across startups

    silent = str(silent).lower() == "true" # type: ignore

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        if state is not None:
            if isinstance(state, bool):
                target_state = state
            else:
                if not isinstance(state, str):
                    return {
                        "success": False,
                        "error": "State must be a boolean or 'true'/'false'."
                    }

                cleaned_state = state.strip().lower()

                if cleaned_state not in {"true", "false"}:
                    return {
                        "success": False,
                        "error": "State must be a boolean or 'true'/'false'."
                    }

                target_state = cleaned_state == "true"
        else:
            target_state = None

        # --------------------------------------------------
        # 2. Establish filesystem boundaries & config
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        if not program_dir.exists() or not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        config_path = program_dir / "RUN.txt"

        if not config_path.is_file():
            return {
                "success": False,
                "error": "Program configuration does not exist."
            }

        settings = {}

        with open(config_path, "r", encoding="utf-8") as config:
            for line in config:
                if ":" in line:
                    key, value = line.split(":", 1)
                    settings[key.strip().upper()] = value.strip()

        executable_path = settings.get("PATH")
        executable_type = settings.get("TYPE")

        if not executable_path or not executable_type:
            return {
                "success": False,
                "error": "Invalid program configuration."
            }

        executable_type = executable_type.lower()

        # --------------------------------------------------
        # 3. Validate executable type
        # --------------------------------------------------

        executable_extensions = {
            "powershell": {".ps1"},
            "python": {".py"},
            "batch": {".bat", ".cmd"},
            "executable": {".exe"}
        }

        if executable_type not in executable_extensions:
            return {
                "success": False,
                "error": "Invalid executable type."
            }

        # --------------------------------------------------
        # 4. Resolve and validate repository directory
        # --------------------------------------------------

        repository_dir = (program_dir / "Repository").resolve()

        try:
            repository_dir.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Repository directory escapes program directory."
            }

        if not repository_dir.exists() or not repository_dir.is_dir():
            return {
                "success": False,
                "error": "Repository directory does not exist."
            }

        if not isinstance(silent, bool):
            return {
                "success": False,
                "error": "Silent must be a boolean."
            }

        # --------------------------------------------------
        # 5. Resolve executable path
        # --------------------------------------------------

        executable = Path(executable_path)

        if not executable.is_absolute():
            executable = repository_dir / executable

        executable = executable.resolve()

        try:
            executable.relative_to(repository_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Executable path escapes repository directory."
            }

        # --------------------------------------------------
        # 6. Validate executable file
        # --------------------------------------------------

        if not executable.exists() or not executable.is_file():
            return {
                "success": False,
                "error": "Executable does not exist or is not a file."
            }

        if executable.suffix.lower() not in executable_extensions[executable_type]:
            return {
                "success": False,
                "error": (
                    f"Executable extension '{executable.suffix}' "
                    f"does not match type '{executable_type}'."
                )
            }

        # --------------------------------------------------
        # 7. Validate operating system
        # --------------------------------------------------

        if sys.platform != "win32":
            return {
                "success": False,
                "error": "Startup persistence requires Windows."
            }

        # --------------------------------------------------
        # 8. Determine startup folder and batch path
        # --------------------------------------------------

        appdata = os.environ.get("APPDATA")

        if not appdata:
            return {
                "success": False,
                "error": "APPDATA environment variable is unavailable."
            }

        startup_folder = (
            Path(appdata)
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
            / "Startup"
        )

        startup_folder.mkdir(parents=True, exist_ok=True)

        bat_path = startup_folder / f"{repo}.bat"

        # --------------------------------------------------
        # 9. Determine action (Toggle or Set)
        # --------------------------------------------------

        currently_persistent = bat_path.exists()

        if target_state is None:
            make_persistent = not currently_persistent
        else:
            make_persistent = target_state

        # --------------------------------------------------
        # 10. Apply persistence change
        # --------------------------------------------------

        if make_persistent:

            if executable_type == "python":
                python_executable = (
                    sys.executable.replace("python.exe", "pythonw.exe")
                    if silent
                    else sys.executable
                )

                exec_cmd = f'"{python_executable}" "{executable}"'

            elif executable_type == "powershell":
                exec_cmd = (
                    f'powershell.exe -NoProfile '
                    f'-File "{executable}"'
                )

            elif executable_type == "batch":
                exec_cmd = f'call "{executable}"'

            elif executable_type == "executable":
                exec_cmd = f'"{executable}"'

            bat_content = (
                f'@echo off\n'
                f'REM SILENT: {str(silent).lower()}\n'
                f'cd /d "{program_dir}"\n'
                f'{exec_cmd}\n' # type: ignore
            )

            with open(bat_path, "w", encoding="utf-8") as f:
                f.write(bat_content)

            message = "Program set to persistent across startups."

        else:

            if bat_path.exists():
                bat_path.unlink()

            message = "Program removed from startup persistence."

        # --------------------------------------------------
        # 11. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": message,
            "repo": repo,
            "persistent": make_persistent,
            "startup_file": str(bat_path),
            "silent": silent
        }

    # ------------------------------------------------------
    # 12. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def mig(new_path):
    # Migrate Programs directory and preserve startup persistence

    global PROGRAMS_DIR

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(new_path, str) or not new_path.strip():
            return {
                "success": False,
                "error": "Invalid destination path."
            }

        new_path = new_path.strip()
        destination = Path(new_path)

        if not destination.is_absolute():
            return {
                "success": False,
                "error": "Destination path must be absolute."
            }

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        source_dir = Path(PROGRAMS_DIR).resolve()
        destination_dir = destination.resolve()

        if source_dir == destination_dir:
            return {
                "success": False,
                "error": "Destination is already PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 3. Check source directory existence
        # --------------------------------------------------

        if not source_dir.exists():

            PROGRAMS_DIR = str(destination_dir)

            return {
                "success": True,
                "message": (
                    "PROGRAMS_DIR updated successfully. "
                    "No existing Programs directory needed to be moved."
                ),
                "previous_directory": str(source_dir),
                "new_directory": PROGRAMS_DIR,
                "moved": False
            }

        if not source_dir.is_dir():
            return {
                "success": False,
                "error": "PROGRAMS_DIR is not a directory."
            }

        # --------------------------------------------------
        # 4. Validate destination
        # --------------------------------------------------

        if destination_dir.exists():
            return {
                "success": False,
                "error": "Destination directory already exists."
            }

        try:
            destination_dir.relative_to(source_dir)

            return {
                "success": False,
                "error": "Destination cannot be inside PROGRAMS_DIR."
            }

        except ValueError:
            pass

        destination_dir.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        if not destination_dir.parent.is_dir():
            return {
                "success": False,
                "error": "Destination parent is not a directory."
            }

        # --------------------------------------------------
        # 5. Identify persistent programs
        # --------------------------------------------------

        persistent_repos = []

        if sys.platform == "win32":

            appdata = os.environ.get("APPDATA")

            if appdata:

                startup_folder = (
                    Path(appdata)
                    / "Microsoft"
                    / "Windows"
                    / "Start Menu"
                    / "Programs"
                    / "Startup"
                )

                for program_dir in source_dir.iterdir():

                    if not program_dir.is_dir():
                        continue

                    repo = program_dir.name

                    if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
                        continue

                    startup_file = startup_folder / f"{repo}.bat"

                    if startup_file.exists():
                        persistent_repos.append(repo)

        # --------------------------------------------------
        # 6. Remove existing persistence
        # --------------------------------------------------

        disabled_repos = []
        previous_silent_states = {}

        for repo in persistent_repos:

            startup_file = startup_folder / f"{repo}.bat" # type: ignore

            silent_state = True

            try:
                with open(startup_file, "r", encoding="utf-8") as file:

                    for line in file:

                        if line.upper().startswith("REM SILENT:"):

                            value = line.split(":", 1)[1].strip().lower()

                            silent_state = value == "true"

                            break

            except OSError:
                pass

            previous_silent_states[repo] = silent_state

            result = pst(repo, silent_state, False)

            if not result["success"]:

                for previous_repo in disabled_repos:

                    pst(
                        previous_repo,
                        previous_silent_states[previous_repo],
                        True,
                    )

                return {
                    "success": False,
                    "error": (
                        f"Failed to remove startup persistence "
                        f"for '{repo}'. Migration cancelled."
                    ),
                    "details": result
                }

            disabled_repos.append(repo)

        # --------------------------------------------------
        # 7. Move Programs directory
        # --------------------------------------------------

        try:

            shutil.move(
                str(source_dir),
                str(destination_dir)
            )

        except Exception:

            # Restore persistence at the original location
            for repo in disabled_repos:

                pst(
                    repo,
                    previous_silent_states[repo],
                    True
                )

            raise

        # --------------------------------------------------
        # 8. Update absolute executable paths
        # --------------------------------------------------

        PROGRAMS_DIR = str(destination_dir.resolve())

        path_update_errors = []

        for program_dir in destination_dir.iterdir():

            if not program_dir.is_dir():
                continue

            config_path = program_dir / "RUN.txt"

            if not config_path.is_file():
                continue

            try:

                settings = []

                with open(config_path, "r", encoding="utf-8") as config:
                    settings = config.readlines()

                updated_settings = []

                for line in settings:

                    if ":" not in line:
                        updated_settings.append(line)
                        continue

                    key, value = line.split(":", 1)

                    if key.strip().upper() == "PATH":

                        executable = Path(value.strip())

                        if executable.is_absolute():

                            try:
                                relative_path = executable.relative_to(
                                    source_dir / program_dir.name
                                )

                                executable = (
                                    destination_dir
                                    / program_dir.name
                                    / relative_path
                                )

                                line = f"PATH: {executable}\n"

                            except ValueError:
                                pass

                    updated_settings.append(line)

                with open(config_path, "w", encoding="utf-8") as config:
                    config.writelines(updated_settings)

            except (OSError, UnicodeDecodeError) as e:

                path_update_errors.append({
                    "repo": program_dir.name,
                    "error": str(e)
                })

        # --------------------------------------------------
        # 9. Restore startup persistence
        # --------------------------------------------------

        restored_repos = []
        failed_repos = []

        for repo in disabled_repos:

            result = pst(
                repo,
                previous_silent_states[repo],
                True
            )

            if result["success"]:
                restored_repos.append(repo)

            else:
                failed_repos.append({
                    "repo": repo,
                    "details": result
                })

        # --------------------------------------------------
        # 10. Success
        # --------------------------------------------------

        if failed_repos or path_update_errors:

            return {
                "success": False,
                "error": (
                    "Programs directory migrated, but some "
                    "post-migration operations failed."
                ),
                "previous_directory": str(source_dir),
                "new_directory": PROGRAMS_DIR,
                "moved": True,
                "persistence_restored": restored_repos,
                "persistence_failures": failed_repos,
                "path_update_errors": path_update_errors
            }

        return {
            "success": True,
            "message": "Programs directory migrated successfully.",
            "previous_directory": str(source_dir),
            "new_directory": PROGRAMS_DIR,
            "moved": True,
            "persistence_restored": restored_repos
        }

    # --------------------------------------------------
    # 11. Catch errors
    # --------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def terminate():
    # Remove persistence, stop every program, and delete the Programs directory

    try:
        # --------------------------------------------------
        # 1. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()

        # --------------------------------------------------
        # 2. Check PROGRAMS_DIR existence
        # --------------------------------------------------

        if not base_dir.exists():
            return {
                "success": True,
                "message": "Programs directory does not exist.",
                "deleted": False,
                "deleted_directory": str(base_dir)
            }

        if not base_dir.is_dir():
            return {
                "success": False,
                "error": "PROGRAMS_DIR is not a directory."
            }

        # --------------------------------------------------
        # 3. Validate directory
        # --------------------------------------------------

        base_dir = base_dir.resolve()

        if base_dir == Path(base_dir.anchor):
            return {
                "success": False,
                "error": "Cannot delete a filesystem root directory."
            }

        # --------------------------------------------------
        # 4. Retrieve installed programs
        # --------------------------------------------------

        listing = lst()

        if not listing["success"]:
            return listing

        programs = listing["programs"]

        # --------------------------------------------------
        # 5. Remove startup persistence
        # --------------------------------------------------

        disabled_programs = []
        failed_persistence = []

        for repo in programs:

            result = pst(repo, False, False)

            if result["success"]:

                disabled_programs.append(repo)

            else:

                failed_persistence.append({
                    "repo": repo,
                    "details": result
                })

        # Cancel deletion if persistence removal failed
        if failed_persistence:

            return {
                "success": False,
                "error": (
                    "Some programs could not have their startup "
                    "persistence removed. Deletion cancelled."
                ),
                "persistence_removed": disabled_programs,
                "persistence_failures": failed_persistence
            }

        # --------------------------------------------------
        # 6. Stop all running programs
        # --------------------------------------------------

        stopped_programs = []
        failed_programs = []

        for repo in programs:

            result = stp(repo)

            if result["success"]:

                stopped_programs.append(repo)

            else:

                failed_programs.append({
                    "repo": repo,
                    "details": result
                })

        # Cancel deletion if programs could not be stopped
        if failed_programs:

            return {
                "success": False,
                "error": (
                    "Some programs could not be stopped. "
                    "Deletion cancelled."
                ),
                "persistence_removed": disabled_programs,
                "stopped_programs": stopped_programs,
                "failed_programs": failed_programs
            }

        # --------------------------------------------------
        # 7. Delete Programs directory
        # --------------------------------------------------

        shutil.rmtree(base_dir)

        # --------------------------------------------------
        # 8. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": (
                "All program persistence removed, programs stopped, "
                "and the Programs directory deleted successfully."
            ),
            "deleted": True,
            "persistence_removed": disabled_programs,
            "stopped_programs": stopped_programs,
            "deleted_directory": str(base_dir)
        }

    # ------------------------------------------------------
    # 9. Catch errors instead of crashing
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }from pathlib import Path, PurePosixPath
import io
import os, sys
import stat
import re
import zipfile
import requests
import subprocess
import shutil
import psutil

PROGRAMS_DIR = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "Programs")


def add(owner, repo, executable_path, executable_type="powershell", # type: ignore
        folder_path="/", requirements_path=None):
    # Add program from GitHub and optionally install Python packages

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(owner, str) or not owner.strip():
            return {"success": False, "error": "Invalid GitHub owner."}

        if not isinstance(repo, str) or not repo.strip():
            return {"success": False, "error": "Invalid repository name."}

        if not isinstance(executable_path, str) or not executable_path.strip():
            return {"success": False, "error": "Executable path cannot be empty."}

        if not isinstance(executable_type, str) or executable_type.lower() not in {
            "powershell", "python", "batch", "executable"
        }:
            return {"success": False, "error": "Invalid executable type."}

        if folder_path is not None and not isinstance(folder_path, str):
            return {"success": False, "error": "Folder path must be a string or None."}

        if requirements_path is not None:
            if not isinstance(requirements_path, str) or not requirements_path.strip():
                return {"success": False, "error": "Invalid requirements file path."}

            requirements_path = requirements_path.strip()

        owner = owner.strip()
        repo = repo.strip()
        executable_path = executable_path.strip()
        executable_type = executable_type.lower()

        if not re.fullmatch(r"[A-Za-z0-9-]+", owner):
            return {"success": False, "error": "Invalid GitHub owner."}

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {"success": False, "error": "Invalid repository name."}

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {"success": False, "error": "Program directory escapes PROGRAMS_DIR."}

        repository_dir = program_dir / "Repository"
        config_path = program_dir / "RUN.txt"

        program_dir.mkdir(parents=True, exist_ok=True)

        program_dir = program_dir.resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {"success": False, "error": "Program directory escapes PROGRAMS_DIR."}

        # --------------------------------------------------
        # 3. Validate executable path
        # --------------------------------------------------

        executable = Path(executable_path)

        if not executable.is_absolute():
            executable = repository_dir / executable

        executable = executable.resolve()

        try:
            executable.relative_to(repository_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Executable path must be inside Repository."
            }

        # --------------------------------------------------
        # 4. Validate folder path
        # --------------------------------------------------

        cleaned_folder = (folder_path or "").strip("/")

        if "\\" in cleaned_folder:
            return {"success": False, "error": "Invalid folder path."}

        if cleaned_folder:
            parts = cleaned_folder.split("/")

            if any(part in ("", ".", "..") for part in parts):
                return {"success": False, "error": "Invalid folder path."}

        # --------------------------------------------------
        # 5. Download repository
        # --------------------------------------------------

        zip_url = f"https://github.com/{owner}/{repo}/archive/refs/heads/main.zip"

        response = requests.get(zip_url, timeout=30)
        response.raise_for_status()

        root_prefix = f"{repo}-main/"
        target_prefix = (
            f"{root_prefix}{cleaned_folder}/"
            if cleaned_folder else root_prefix
        )

        # --------------------------------------------------
        # 6. Extract files safely
        # --------------------------------------------------

        repository_dir.mkdir(parents=True, exist_ok=True)
        repository_dir = repository_dir.resolve()

        try:
            repository_dir.relative_to(program_dir)
        except ValueError:
            return {"success": False, "error": "Repository directory escapes program directory."}

        extracted = 0

        with zipfile.ZipFile(io.BytesIO(response.content)) as zf:

            for member in zf.infolist():

                filename = member.filename

                if member.is_dir() or not filename.startswith(target_prefix):
                    continue

                if filename.startswith("/") or "\\" in filename:
                    return {
                        "success": False,
                        "error": f"Unsafe ZIP entry: {filename}"
                    }

                zip_path = PurePosixPath(filename)

                if any(part in ("", ".", "..") for part in zip_path.parts):
                    return {
                        "success": False,
                        "error": f"Unsafe ZIP entry: {filename}"
                    }

                mode = member.external_attr >> 16

                if stat.S_ISLNK(mode):
                    return {
                        "success": False,
                        "error": f"ZIP symbolic links are not allowed: {filename}"
                    }

                relative_path = filename[len(target_prefix):]

                if not relative_path:
                    continue

                dest_path = (repository_dir / relative_path).resolve()

                try:
                    dest_path.relative_to(repository_dir)
                except ValueError:
                    return {
                        "success": False,
                        "error": f"File extraction outside Repository is forbidden: {filename}"
                    }

                dest_path.parent.mkdir(parents=True, exist_ok=True)

                resolved_parent = dest_path.parent.resolve()

                try:
                    resolved_parent.relative_to(repository_dir)
                except ValueError:
                    return {
                        "success": False,
                        "error": f"Unsafe destination directory: {relative_path}"
                    }

                with zf.open(member) as source, open(dest_path, "wb") as target:
                    while chunk := source.read(1024 * 1024):
                        target.write(chunk)

                extracted += 1

        # --------------------------------------------------
        # 7. Ensure executable path is valid
        # --------------------------------------------------

        executable = executable.resolve()

        try:
            executable.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Executable path escaped program directory."
            }

        if not executable.exists() or not executable.is_file():
            return {
                "success": False,
                "error": "Executable path does not exist or is not a file."
            }

        executable_extensions = {
            "powershell": {".ps1"},
            "python": {".py"},
            "batch": {".bat", ".cmd"},
            "executable": {".exe"}
        }

        if executable.suffix.lower() not in executable_extensions[executable_type]:
            return {
                "success": False,
                "error": (
                    f"Executable file extension '{executable.suffix}' "
                    f"does not match type '{executable_type}'."
                )
            }

        # --------------------------------------------------
        # 8. Validate requirements file
        # --------------------------------------------------

        requirements = None

        if requirements_path:

            requirements = Path(requirements_path)

            if not requirements.is_absolute():
                requirements = repository_dir / requirements

            requirements = requirements.resolve()

            try:
                requirements.relative_to(program_dir)
            except ValueError:
                return {
                    "success": False,
                    "error": "Requirements file must be inside the program directory."
                }

            if not requirements.exists() or not requirements.is_file():
                return {
                    "success": False,
                    "error": "Requirements file does not exist or is not a file."
                }

            if requirements.suffix.lower() != ".txt":
                return {
                    "success": False,
                    "error": "Requirements file must have a .txt extension."
                }

            try:
                with open(requirements, "r", encoding="utf-8") as file:
                    file.read()
            except UnicodeDecodeError:
                return {
                    "success": False,
                    "error": "Requirements file contains invalid text encoding."
                }

        # --------------------------------------------------
        # 9. Install Python packages
        # --------------------------------------------------

        package_output = None

        if requirements:

            process = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "-r",
                    str(requirements)
                ],
                cwd=str(repository_dir),
                capture_output=True,
                text=True,
                timeout=600,
                shell=False
            )

            package_output = {
                "returncode": process.returncode,
                "stdout": process.stdout,
                "stderr": process.stderr
            }

            if process.returncode != 0:
                return {
                    "success": False,
                    "error": "Failed to install Python packages.",
                    "repo": repo,
                    "requirements": str(requirements),
                    **package_output
                }

        # --------------------------------------------------
        # 10. Write configuration
        # --------------------------------------------------

        config_path = config_path.resolve()

        try:
            config_path.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Configuration path escaped program directory."
            }

        with open(config_path, "w", encoding="utf-8") as config:
            config.write(
                f"OWNER: {owner}\n"
                f"REPO: {repo}\n"
                f"PATH: {executable_path}\n"
                f"TYPE: {executable_type}\n"
                f"FOLDER: {cleaned_folder}\n"
                f"REQUIREMENTS: {requirements_path or ''}"
            )

        # --------------------------------------------------
        # 11. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program added successfully.",
            "owner": owner,
            "repo": repo,
            "executable": str(executable),
            "type": executable_type,
            "extracted_files": extracted,
            "requirements": str(requirements) if requirements else None,
            "packages_installed": requirements is not None,
            "package_output": package_output
        }

    # ------------------------------------------------------
    # 12. Catch errors instead of crashing
    # ------------------------------------------------------

    except requests.exceptions.Timeout:
        return {"success": False, "error": "GitHub request timed out."}

    except requests.exceptions.HTTPError as e:
        return {"success": False, "error": f"GitHub HTTP error: {e}"}

    except requests.exceptions.RequestException as e:
        return {"success": False, "error": f"GitHub request failed: {e}"}

    except zipfile.BadZipFile:
        return {"success": False, "error": "Downloaded file is not a valid ZIP archive."}

    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Python package installation timed out."}

    except PermissionError as e:
        return {"success": False, "error": f"Permission denied: {e}"}

    except UnicodeDecodeError:
        return {"success": False, "error": "Requirements file contains invalid text encoding."}

    except OSError as e:
        return {"success": False, "error": f"Filesystem error: {e}"}

    except Exception as e:
        return {"success": False, "error": f"Unexpected error: {e}"}

def del_(repo):
    # Delete program

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {"success": False, "error": "Invalid repository name."}

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {"success": False, "error": "Invalid repository name."}

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        # Ensure program directory is inside PROGRAMS_DIR
        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        # Prevent deletion of PROGRAMS_DIR itself
        if program_dir == base_dir:
            return {
                "success": False,
                "error": "Cannot delete PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 3. Check program existence
        # --------------------------------------------------

        if not program_dir.exists():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        if not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program path is not a directory."
            }

        # --------------------------------------------------
        # 4. Resolve and validate directory again
        # --------------------------------------------------

        program_dir = program_dir.resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escaped PROGRAMS_DIR."
            }

        if program_dir == base_dir:
            return {
                "success": False,
                "error": "Cannot delete PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 5. Delete program directory
        # --------------------------------------------------

        shutil.rmtree(program_dir)

        # --------------------------------------------------
        # 6. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program deleted successfully.",
            "repo": repo,
            "deleted_directory": str(program_dir)
        }

    # ------------------------------------------------------
    # 7. Catch errors instead of crashing
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def upd(repo):
    # Update program

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        # --------------------------------------------------
        # 2. Read existing configuration
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        config_path = program_dir / "RUN.txt"

        if not config_path.is_file():
            return {
                "success": False,
                "error": "Program configuration does not exist."
            }

        settings = {}

        with open(config_path, "r", encoding="utf-8") as config:
            for line in config:
                if ":" in line:
                    key, value = line.split(":", 1)
                    settings[key.strip().upper()] = value.strip()

        owner = settings.get("OWNER")
        executable_path = settings.get("PATH")
        executable_type = settings.get("TYPE")
        folder_path = settings.get("FOLDER", "/")
        requirements_path = settings.get("REQUIREMENTS", "")

        if not all([owner, executable_path, executable_type]):
            return {
                "success": False,
                "error": "Invalid program configuration."
            }

        # --------------------------------------------------
        # 3. Delete existing program
        # --------------------------------------------------

        deletion = del_(repo)

        if not deletion["success"]:
            return deletion

        # --------------------------------------------------
        # 4. Reinstall program
        # --------------------------------------------------

        installation = add(
            owner=owner,
            repo=repo,
            executable_path=executable_path,
            executable_type=executable_type, # type: ignore
            folder_path=folder_path,
            requirements_path=requirements_path
        )

        if not installation["success"]:
            return {
                "success": False,
                "error": "Program deleted, but reinstallation failed.",
                "details": installation
            }

        # --------------------------------------------------
        # 5. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program updated successfully.",
            "owner": owner,
            "repo": repo,
            "executable": installation["executable"],
            "type": installation["type"],
            "extracted_files": installation["extracted_files"],
            "requirements": installation["requirements"],
            "packages_installed": installation["packages_installed"],
            "package_output": installation["package_output"]
        }

    # ------------------------------------------------------
    # 6. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def run(repo, silent=True):
    # Run program

    silent = str(silent).lower() == "true" # type: ignore

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {"success": False, "error": "Invalid repository name."}

        if not isinstance(silent, bool):
            return {"success": False, "error": "Silent must be a boolean."}

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {"success": False, "error": "Invalid repository name."}

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        if not program_dir.exists() or not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        # --------------------------------------------------
        # 3. Read configuration
        # --------------------------------------------------

        config_path = program_dir / "RUN.txt"

        if not config_path.is_file():
            return {
                "success": False,
                "error": "Program configuration does not exist."
            }

        settings = {}

        with open(config_path, "r", encoding="utf-8") as config:
            for line in config:
                if ":" in line:
                    key, value = line.split(":", 1)
                    settings[key.strip().upper()] = value.strip()

        executable_path = settings.get("PATH")
        executable_type = settings.get("TYPE")

        if not executable_path or not executable_type:
            return {
                "success": False,
                "error": "Invalid program configuration."
            }

        executable_type = executable_type.lower()

        # --------------------------------------------------
        # 4. Validate executable type
        # --------------------------------------------------

        executable_extensions = {
            "powershell": {".ps1"},
            "python": {".py"},
            "batch": {".bat", ".cmd"},
            "executable": {".exe"}
        }

        if executable_type not in executable_extensions:
            return {
                "success": False,
                "error": "Invalid executable type."
            }

        # --------------------------------------------------
        # 5. Resolve executable path
        # --------------------------------------------------

        executable = Path(executable_path)

        if not executable.is_absolute():
            executable = program_dir / "Repository" / executable

        executable = executable.resolve()

        try:
            executable.relative_to(program_dir / "Repository")
        except ValueError:
            return {
                "success": False,
                "error": "Executable path escapes repository directory."
            }

        if not executable.exists() or not executable.is_file():
            return {
                "success": False,
                "error": "Executable does not exist or is not a file."
            }

        if executable.suffix.lower() not in executable_extensions[executable_type]:
            return {
                "success": False,
                "error": "Executable extension does not match its configured type."
            }

        # --------------------------------------------------
        # 6. Construct command
        # --------------------------------------------------

        creation_flags = 0
        startupinfo = None
        popen_options = {}

        if executable_type == "powershell":

            if sys.platform != "win32":
                return {
                    "success": False,
                    "error": "PowerShell execution requires Windows."
                }

            command = [
                "powershell.exe",
                "-NoProfile",
                "-File",
                str(executable)
            ]

        elif executable_type == "python":

            command = [
                sys.executable,
                str(executable)
            ]

        elif executable_type == "batch":

            if sys.platform != "win32":
                return {
                    "success": False,
                    "error": "Batch execution requires Windows."
                }

            command = [
                os.environ.get("COMSPEC", "cmd.exe"),
                "/c",
                str(executable)
            ]

        elif executable_type == "executable":

            command = [
                str(executable)
            ]

        # --------------------------------------------------
        # 7. Configure execution mode
        # --------------------------------------------------

        if silent:

            popen_options.update({
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL
            })

            if sys.platform == "win32":

                creation_flags = (
                    subprocess.DETACHED_PROCESS |
                    subprocess.CREATE_NEW_PROCESS_GROUP
                )

                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

            else:

                popen_options["start_new_session"] = True

        else:

            if sys.platform == "win32":

                creation_flags = subprocess.CREATE_NEW_CONSOLE

            else:

                popen_options.update({
                    "stdin": None,
                    "stdout": None,
                    "stderr": None
                })

        # --------------------------------------------------
        # 8. Start process
        # --------------------------------------------------

        process = subprocess.Popen(
            command,  # type: ignore
            cwd=str(program_dir),
            shell=False,
            creationflags=creation_flags,
            startupinfo=startupinfo,
            **popen_options
        )

        # --------------------------------------------------
        # 9. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program started successfully.",
            "repo": repo,
            "executable": str(executable),
            "type": executable_type,
            "pid": process.pid,
            "silent": silent,
            "mode": "background" if silent else "terminal"
        }

    # ------------------------------------------------------
    # 10. Catch errors
    # ------------------------------------------------------

    except FileNotFoundError as e:
        return {
            "success": False,
            "error": f"Required executable or interpreter not found: {e}"
        }

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Process execution failed: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def stp(repo):
    # Stop program

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {"success": False, "error": "Invalid repository name."}

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {"success": False, "error": "Invalid repository name."}

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        if not program_dir.exists() or not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        # --------------------------------------------------
        # 3. Resolve and validate program directory
        # --------------------------------------------------

        program_dir = program_dir.resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escaped PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 4. Find matching processes
        # --------------------------------------------------

        matching_processes = []

        for process in psutil.process_iter(
            ["pid", "name", "cmdline", "cwd"]
        ):

            try:
                process_info = process.info

                cwd = process_info.get("cwd")

                if not cwd:
                    continue

                process_dir = Path(cwd).resolve()

                if process_dir == program_dir:
                    matching_processes.append(process)

            except (
                psutil.NoSuchProcess,
                psutil.AccessDenied,
                psutil.ZombieProcess,
                OSError
            ):
                continue

        # --------------------------------------------------
        # 5. Check running instances
        # --------------------------------------------------

        if not matching_processes:
            return {
                "success": True,
                "message": "No running instances were found.",
                "repo": repo,
                "stopped": 0,
                "pids": []
            }

        # --------------------------------------------------
        # 6. Terminate matching processes
        # --------------------------------------------------

        stopped = []
        failed = []

        for process in matching_processes:

            try:
                process.terminate()
                stopped.append(process)

            except psutil.NoSuchProcess:
                continue

            except psutil.AccessDenied:
                failed.append(process.pid)

        # --------------------------------------------------
        # 7. Wait for termination
        # --------------------------------------------------

        _, alive = psutil.wait_procs(
            stopped,
            timeout=5
        )

        # Force-kill processes that did not terminate
        for process in alive:

            try:
                process.kill()

            except psutil.NoSuchProcess:
                continue

            except psutil.AccessDenied:
                failed.append(process.pid)

        # Wait for force-killed processes
        if alive:
            psutil.wait_procs(alive, timeout=3)

        # --------------------------------------------------
        # 8. Success
        # --------------------------------------------------

        terminated_pids = [
            process.pid
            for process in stopped
            if not process.is_running()
        ]

        remaining_pids = [
            process.pid
            for process in stopped
            if process.is_running()
        ]

        failed.extend(remaining_pids)

        return {
            "success": len(failed) == 0,
            "message": (
                "All program instances stopped successfully."
                if not failed
                else "Some program instances could not be stopped."
            ),
            "repo": repo,
            "stopped": len(terminated_pids),
            "pids": terminated_pids,
            "failed": list(set(failed))
        }

    # ------------------------------------------------------
    # 9. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Process termination failed: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def rst(repo, silent=True):
    # Restart program

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        # --------------------------------------------------
        # 2. Stop existing instances
        # --------------------------------------------------

        stopping = stp(repo)

        if not stopping["success"]:
            return {
                "success": False,
                "error": "Failed to stop existing program instances.",
                "details": stopping
            }

        # --------------------------------------------------
        # 3. Start program
        # --------------------------------------------------

        starting = run(repo, silent)

        if not starting["success"]:
            return {
                "success": False,
                "error": "Program stopped, but restarting failed.",
                "details": starting
            }

        # --------------------------------------------------
        # 4. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program restarted successfully.",
            "repo": repo,
            "stopped": stopping["stopped"],
            "stopped_pids": stopping["pids"],
            "executable": starting["executable"],
            "type": starting["type"],
            "pid": starting["pid"],
            "silent": starting["silent"],
            "mode": starting["mode"]
        }

    # ------------------------------------------------------
    # 5. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Process restart failed: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def mod(owner, repo, executable_path, executable_type="powershell", folder_path="/"):
    # Modify program configuration without reinstalling
    # Preserve existing requirements and other settings

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(owner, str) or not owner.strip():
            return {"success": False, "error": "Invalid GitHub owner."}

        if not isinstance(repo, str) or not repo.strip():
            return {"success": False, "error": "Invalid repository name."}

        if not isinstance(executable_path, str) or not executable_path.strip():
            return {"success": False, "error": "Executable path cannot be empty."}

        if not isinstance(executable_type, str) or executable_type.lower() not in {
            "powershell", "python", "batch", "executable"
        }:
            return {"success": False, "error": "Invalid executable type."}

        if folder_path is not None and not isinstance(folder_path, str):
            return {"success": False, "error": "Folder path must be a string or None."}

        owner = owner.strip()
        repo = repo.strip()
        executable_path = executable_path.strip()
        executable_type = executable_type.lower()

        if not re.fullmatch(r"[A-Za-z0-9-]+", owner):
            return {"success": False, "error": "Invalid GitHub owner."}

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {"success": False, "error": "Invalid repository name."}

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        if not program_dir.exists() or not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        program_dir = program_dir.resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escaped PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 3. Validate folder path
        # --------------------------------------------------

        cleaned_folder = (folder_path or "").strip("/")

        if "\\" in cleaned_folder:
            return {"success": False, "error": "Invalid folder path."}

        if cleaned_folder:
            parts = cleaned_folder.split("/")

            if any(part in ("", ".", "..") for part in parts):
                return {"success": False, "error": "Invalid folder path."}

        # --------------------------------------------------
        # 4. Validate repository directory
        # --------------------------------------------------

        repository_dir = (program_dir / "Repository").resolve()

        try:
            repository_dir.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Repository directory escapes program directory."
            }

        # --------------------------------------------------
        # 5. Validate executable path
        # --------------------------------------------------

        executable = Path(executable_path)

        if not executable.is_absolute():
            executable = repository_dir / executable

        executable = executable.resolve()

        try:
            executable.relative_to(repository_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Executable path must be inside the repository directory."
            }

        # --------------------------------------------------
        # 6. Verify executable exists
        # --------------------------------------------------

        if not executable.exists() or not executable.is_file():
            return {
                "success": False,
                "error": "Executable path does not exist or is not a file."
            }

        executable_extensions = {
            "powershell": {".ps1"},
            "python": {".py"},
            "batch": {".bat", ".cmd"},
            "executable": {".exe"}
        }

        if executable.suffix.lower() not in executable_extensions[executable_type]:
            return {
                "success": False,
                "error": (
                    f"Executable file extension '{executable.suffix}' "
                    f"does not match type '{executable_type}'."
                )
            }

        # --------------------------------------------------
        # 7. Validate configuration path
        # --------------------------------------------------

        config_path = program_dir / "RUN.txt"

        if not config_path.is_file():
            return {
                "success": False,
                "error": "Program configuration does not exist."
            }

        config_path = config_path.resolve()

        try:
            config_path.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Configuration path escaped program directory."
            }

        # --------------------------------------------------
        # 8. Read existing configuration
        # --------------------------------------------------

        settings = {}

        with open(config_path, "r", encoding="utf-8") as config:
            for line in config:

                if ":" not in line:
                    continue

                key, value = line.split(":", 1)

                settings[key.strip().upper()] = value.strip()

        # Preserve existing requirements
        requirements_path = settings.get("REQUIREMENTS", "")

        # --------------------------------------------------
        # 9. Update configuration
        # --------------------------------------------------

        settings.update({
            "OWNER": owner,
            "REPO": repo,
            "PATH": executable_path,
            "TYPE": executable_type,
            "FOLDER": cleaned_folder,
            "REQUIREMENTS": requirements_path
        })

        with open(config_path, "w", encoding="utf-8") as config:

            for key, value in settings.items():
                config.write(f"{key}: {value}\n")

        # --------------------------------------------------
        # 10. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": "Program configuration modified successfully.",
            "owner": owner,
            "repo": repo,
            "executable": str(executable),
            "type": executable_type,
            "folder": cleaned_folder,
            "requirements": requirements_path or None
        }

    # --------------------------------------------------
    # 11. Catch errors
    # --------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def lst():
    # List all programs

    try:
        # --------------------------------------------------
        # 1. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()

        # --------------------------------------------------
        # 2. Check PROGRAMS_DIR existence
        # --------------------------------------------------

        if not base_dir.exists():
            return {
                "success": True,
                "message": "No programs have been installed.",
                "count": 0,
                "programs": []
            }

        if not base_dir.is_dir():
            return {
                "success": False,
                "error": "PROGRAMS_DIR is not a directory."
            }

        # --------------------------------------------------
        # 3. Find installed programs
        # --------------------------------------------------

        programs = []

        for program_dir in base_dir.iterdir():

            # Only include directories
            if not program_dir.is_dir():
                continue

            # Resolve and validate directory
            resolved_dir = program_dir.resolve()

            try:
                resolved_dir.relative_to(base_dir)
            except ValueError:
                continue

            # Add repository name
            programs.append(program_dir.name)

        # --------------------------------------------------
        # 4. Sort program names
        # --------------------------------------------------

        programs.sort(key=str.lower)

        # --------------------------------------------------
        # 5. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": (
                "Programs retrieved successfully."
                if programs
                else "No programs have been installed."
            ),
            "count": len(programs),
            "programs": programs
        }

    # ------------------------------------------------------
    # 6. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def ifo(repo=None):
    # Get program information, status, and performance metrics

    try:
        # --------------------------------------------------
        # 1. Validate input
        # --------------------------------------------------

        if repo is not None:

            if not isinstance(repo, str) or not repo.strip():
                return {
                    "success": False,
                    "error": "Invalid repository name."
                }

            repo = repo.strip()

            if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
                return {
                    "success": False,
                    "error": "Invalid repository name."
                }

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()

        if not base_dir.exists():
            return {
                "success": True,
                "message": "No programs have been installed.",
                "count": 0,
                "programs": []
            }

        if not base_dir.is_dir():
            return {
                "success": False,
                "error": "PROGRAMS_DIR is not a directory."
            }

        # --------------------------------------------------
        # 3. Find programs using lst()
        # --------------------------------------------------

        if repo is not None:

            program_names = [repo]

        else:

            listing = lst()

            if not listing["success"]:
                return listing

            program_names = listing["programs"]

            if not program_names:
                return {
                    "success": True,
                    "message": "No programs have been installed.",
                    "count": 0,
                    "programs": []
                }

        programs = []

        # --------------------------------------------------
        # 4. Inspect each program
        # --------------------------------------------------

        for program_name in program_names:

            program_dir = (base_dir / program_name).resolve()

            try:
                program_dir.relative_to(base_dir)
            except ValueError:
                continue

            if not program_dir.exists() or not program_dir.is_dir():

                if repo is not None:
                    return {
                        "success": False,
                        "error": "Program does not exist."
                    }

                continue

            repository_dir = program_dir / "Repository"
            config_path = program_dir / "RUN.txt"

            # --------------------------------------------------
            # 5. Read RUN.txt
            # --------------------------------------------------

            if not config_path.is_file():

                if repo is not None:
                    return {
                        "success": False,
                        "error": "Program configuration does not exist."
                    }

                programs.append({
                    "success": False,
                    "repo": program_name,
                    "status": "unknown",
                    "error": "Program configuration does not exist."
                })

                continue

            settings = {}

            with open(config_path, "r", encoding="utf-8") as config:

                for line in config:

                    if ":" not in line:
                        continue

                    key, value = line.split(":", 1)

                    settings[key.strip().upper()] = value.strip()

            owner = settings.get("OWNER")
            configured_repo = settings.get("REPO")
            executable_path = settings.get("PATH")
            executable_type = settings.get("TYPE")
            folder_path = settings.get("FOLDER", "")

            # --------------------------------------------------
            # 6. Validate configuration
            # --------------------------------------------------

            configuration_valid = all([
                owner,
                configured_repo,
                executable_path,
                executable_type
            ])

            executable = None
            executable_exists = False

            if configuration_valid:

                executable_type = executable_type.lower() # type: ignore

                executable = Path(executable_path) # type: ignore

                if not executable.is_absolute():
                    executable = repository_dir / executable

                executable = executable.resolve()

                executable_extensions = {
                    "powershell": {".ps1"},
                    "python": {".py"},
                    "batch": {".bat", ".cmd"},
                    "executable": {".exe"}
                }

                try:

                    executable.relative_to(repository_dir.resolve())

                    configuration_valid = (
                        executable_type in executable_extensions
                        and executable.suffix.lower()
                        in executable_extensions.get(executable_type, set())
                    )

                    executable_exists = (
                        executable.exists()
                        and executable.is_file()
                    )

                except ValueError:

                    configuration_valid = False

            # --------------------------------------------------
            # 7. Find running processes
            # --------------------------------------------------

            matching_processes = []
            inaccessible_processes = 0

            for process in psutil.process_iter(
                ["pid", "name", "cmdline", "cwd", "create_time"]
            ):

                try:

                    process_info = process.info
                    cwd = process_info.get("cwd")

                    if not cwd:
                        continue

                    process_dir = Path(cwd).resolve()

                    if process_dir == program_dir:
                        matching_processes.append(process)

                except (
                    psutil.NoSuchProcess,
                    psutil.ZombieProcess
                ):
                    continue

                except (
                    psutil.AccessDenied,
                    OSError
                ):
                    inaccessible_processes += 1

            # --------------------------------------------------
            # 8. Collect performance metrics
            # --------------------------------------------------

            process_details = []

            total_cpu = 0.0
            total_memory = 0
            total_memory_percent = 0.0

            for process in matching_processes:

                try:

                    cpu = process.cpu_percent(interval=None)

                    memory = process.memory_info()

                    memory_percent = process.memory_percent()

                    create_time = process.create_time()

                    uptime_seconds = max(
                        0,
                        __import__("time").time() - create_time
                    )

                    process_details.append({

                        "pid": process.pid,

                        "name": process.name(),

                        "cpu_percent": round(cpu, 2),

                        "memory": {
                            "bytes": memory.rss,
                            "mb": round(
                                memory.rss / (1024 ** 2),
                                2
                            ),
                            "percent": round(memory_percent, 2)
                        },

                        "create_time": create_time,

                        "uptime_seconds": round(
                            uptime_seconds,
                            2
                        )

                    })

                    total_cpu += cpu
                    total_memory += memory.rss
                    total_memory_percent += memory_percent

                except (
                    psutil.NoSuchProcess,
                    psutil.ZombieProcess
                ):
                    continue

                except psutil.AccessDenied:
                    inaccessible_processes += 1

            # --------------------------------------------------
            # 9. Calculate installation information
            # --------------------------------------------------

            installed_files = 0
            installation_size = 0

            if repository_dir.is_dir():

                for root, dirs, files in os.walk(repository_dir):

                    # Ignore symbolic-link directories
                    dirs[:] = [
                        directory
                        for directory in dirs
                        if not os.path.islink(
                            os.path.join(root, directory)
                        )
                    ]

                    for filename in files:

                        file_path = os.path.join(root, filename)

                        try:

                            if os.path.islink(file_path):
                                continue

                            installed_files += 1

                            installation_size += os.path.getsize(
                                file_path
                            )

                        except OSError:
                            continue

            # --------------------------------------------------
            # 10. Determine program status
            # --------------------------------------------------

            running_count = len(process_details)

            if running_count > 0:
                status = "on"

            elif inaccessible_processes > 0:
                status = "unknown"

            else:
                status = "off"

            # --------------------------------------------------
            # 11. Construct program information
            # --------------------------------------------------

            program_info = {

                "success": True,

                "repo": program_name,

                "status": status,

                "running_instances": running_count,

                "processes": process_details,

                "performance": {

                    "cpu_percent": round(total_cpu, 2),

                    "memory": {
                        "bytes": total_memory,
                        "mb": round(
                            total_memory / (1024 ** 2),
                            2
                        ),
                        "percent": round(
                            total_memory_percent,
                            2
                        )
                    }

                },

                "github": {

                    "owner": owner,

                    "repo": configured_repo,

                    "url": (
                        f"https://github.com/{owner}/{configured_repo}"
                        if owner and configured_repo
                        else None
                    )

                },

                "executable": {

                    "path": (
                        str(executable)
                        if executable
                        else executable_path
                    ),

                    "type": executable_type,

                    "exists": executable_exists

                },

                "installation": {

                    "directory": str(program_dir),

                    "repository_directory": str(repository_dir),

                    "repository_exists": repository_dir.is_dir(),

                    "files": installed_files,

                    "size": {
                        "bytes": installation_size,
                        "mb": round(
                            installation_size / (1024 ** 2),
                            2
                        )
                    }

                },

                "configuration": {

                    "valid": configuration_valid,

                    "path": str(config_path),

                    "folder": folder_path,

                    "settings": settings

                },

                "system": {

                    "platform": sys.platform,

                    "python_version": sys.version.split()[0],

                    "inaccessible_processes": inaccessible_processes

                }

            }

            programs.append(program_info)

        # --------------------------------------------------
        # 12. Return results
        # --------------------------------------------------

        if repo is not None:

            if not programs:
                return {
                    "success": False,
                    "error": "Unable to retrieve program information."
                }

            return programs[0]

        return {

            "success": True,

            "message": "Program information retrieved successfully.",

            "count": len(programs),

            "programs": programs

        }

    # ------------------------------------------------------
    # 13. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def sms(repo):
    # Remove Mark of the Web from program so it runs without triggering SmartScreen

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        if not program_dir.exists() or not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        program_dir = program_dir.resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escaped PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 3. Read configuration
        # --------------------------------------------------

        config_path = program_dir / "RUN.txt"

        if not config_path.is_file():
            return {
                "success": False,
                "error": "Program configuration does not exist."
            }

        settings = {}

        with open(config_path, "r", encoding="utf-8") as config:
            for line in config:

                if ":" not in line:
                    continue

                key, value = line.split(":", 1)
                settings[key.strip().upper()] = value.strip()

        executable_path = settings.get("PATH")
        executable_type = settings.get("TYPE")

        if not executable_path or not executable_type:
            return {
                "success": False,
                "error": "Invalid program configuration."
            }

        executable_type = executable_type.lower()

        # --------------------------------------------------
        # 4. Validate executable type
        # --------------------------------------------------

        executable_extensions = {
            "powershell": {".ps1"},
            "python": {".py"},
            "batch": {".bat", ".cmd"},
            "executable": {".exe"}
        }

        if executable_type not in executable_extensions:
            return {
                "success": False,
                "error": "Invalid executable type."
            }

        if sys.platform != "win32":
            return {
                "success": False,
                "error": "Unblock-File functionality requires Windows."
            }

        # --------------------------------------------------
        # 5. Resolve executable path
        # --------------------------------------------------

        repository_dir = (program_dir / "Repository").resolve()

        try:
            repository_dir.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Repository directory escapes program directory."
            }

        executable = Path(executable_path)

        if not executable.is_absolute():
            executable = repository_dir / executable

        executable = executable.resolve()

        try:
            executable.relative_to(repository_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Executable path escapes repository directory."
            }

        # --------------------------------------------------
        # 6. Verify executable
        # --------------------------------------------------

        if not executable.exists() or not executable.is_file():
            return {
                "success": False,
                "error": "Executable does not exist or is not a file."
            }

        if executable.suffix.lower() not in executable_extensions[executable_type]:
            return {
                "success": False,
                "error": "Executable extension does not match its configured type."
            }

        # --------------------------------------------------
        # 7. Remove Mark of the Web
        # --------------------------------------------------

        zone_identifier = str(executable) + ":Zone.Identifier"

        try:
            os.remove(zone_identifier)

            unblocked = True

        except FileNotFoundError:

            unblocked = False

        # --------------------------------------------------
        # 8. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": (
                "Program executable unblocked successfully."
                if unblocked
                else "Program executable was already unblocked."
            ),
            "repo": repo,
            "executable": str(executable),
            "type": executable_type,
            "unblocked": unblocked
        }

    # ------------------------------------------------------
    # 9. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def pst(repo, silent, state=None):
    # Toggle or set program persistence across startups

    silent = str(silent).lower() == "true" # type: ignore

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(repo, str) or not repo.strip():
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        repo = repo.strip()

        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
            return {
                "success": False,
                "error": "Invalid repository name."
            }

        if state is not None:
            if isinstance(state, bool):
                target_state = state
            else:
                if not isinstance(state, str):
                    return {
                        "success": False,
                        "error": "State must be a boolean or 'true'/'false'."
                    }

                cleaned_state = state.strip().lower()

                if cleaned_state not in {"true", "false"}:
                    return {
                        "success": False,
                        "error": "State must be a boolean or 'true'/'false'."
                    }

                target_state = cleaned_state == "true"
        else:
            target_state = None

        # --------------------------------------------------
        # 2. Establish filesystem boundaries & config
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()
        program_dir = (base_dir / repo).resolve()

        try:
            program_dir.relative_to(base_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Program directory escapes PROGRAMS_DIR."
            }

        if not program_dir.exists() or not program_dir.is_dir():
            return {
                "success": False,
                "error": "Program does not exist."
            }

        config_path = program_dir / "RUN.txt"

        if not config_path.is_file():
            return {
                "success": False,
                "error": "Program configuration does not exist."
            }

        settings = {}

        with open(config_path, "r", encoding="utf-8") as config:
            for line in config:
                if ":" in line:
                    key, value = line.split(":", 1)
                    settings[key.strip().upper()] = value.strip()

        executable_path = settings.get("PATH")
        executable_type = settings.get("TYPE")

        if not executable_path or not executable_type:
            return {
                "success": False,
                "error": "Invalid program configuration."
            }

        executable_type = executable_type.lower()

        # --------------------------------------------------
        # 3. Validate executable type
        # --------------------------------------------------

        executable_extensions = {
            "powershell": {".ps1"},
            "python": {".py"},
            "batch": {".bat", ".cmd"},
            "executable": {".exe"}
        }

        if executable_type not in executable_extensions:
            return {
                "success": False,
                "error": "Invalid executable type."
            }

        # --------------------------------------------------
        # 4. Resolve and validate repository directory
        # --------------------------------------------------

        repository_dir = (program_dir / "Repository").resolve()

        try:
            repository_dir.relative_to(program_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Repository directory escapes program directory."
            }

        if not repository_dir.exists() or not repository_dir.is_dir():
            return {
                "success": False,
                "error": "Repository directory does not exist."
            }

        if not isinstance(silent, bool):
            return {
                "success": False,
                "error": "Silent must be a boolean."
            }

        # --------------------------------------------------
        # 5. Resolve executable path
        # --------------------------------------------------

        executable = Path(executable_path)

        if not executable.is_absolute():
            executable = repository_dir / executable

        executable = executable.resolve()

        try:
            executable.relative_to(repository_dir)
        except ValueError:
            return {
                "success": False,
                "error": "Executable path escapes repository directory."
            }

        # --------------------------------------------------
        # 6. Validate executable file
        # --------------------------------------------------

        if not executable.exists() or not executable.is_file():
            return {
                "success": False,
                "error": "Executable does not exist or is not a file."
            }

        if executable.suffix.lower() not in executable_extensions[executable_type]:
            return {
                "success": False,
                "error": (
                    f"Executable extension '{executable.suffix}' "
                    f"does not match type '{executable_type}'."
                )
            }

        # --------------------------------------------------
        # 7. Validate operating system
        # --------------------------------------------------

        if sys.platform != "win32":
            return {
                "success": False,
                "error": "Startup persistence requires Windows."
            }

        # --------------------------------------------------
        # 8. Determine startup folder and batch path
        # --------------------------------------------------

        appdata = os.environ.get("APPDATA")

        if not appdata:
            return {
                "success": False,
                "error": "APPDATA environment variable is unavailable."
            }

        startup_folder = (
            Path(appdata)
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
            / "Startup"
        )

        startup_folder.mkdir(parents=True, exist_ok=True)

        bat_path = startup_folder / f"{repo}.bat"

        # --------------------------------------------------
        # 9. Determine action (Toggle or Set)
        # --------------------------------------------------

        currently_persistent = bat_path.exists()

        if target_state is None:
            make_persistent = not currently_persistent
        else:
            make_persistent = target_state

        # --------------------------------------------------
        # 10. Apply persistence change
        # --------------------------------------------------

        if make_persistent:

            if executable_type == "python":
                python_executable = (
                    sys.executable.replace("python.exe", "pythonw.exe")
                    if silent
                    else sys.executable
                )

                exec_cmd = f'"{python_executable}" "{executable}"'

            elif executable_type == "powershell":
                exec_cmd = (
                    f'powershell.exe -NoProfile '
                    f'-File "{executable}"'
                )

            elif executable_type == "batch":
                exec_cmd = f'call "{executable}"'

            elif executable_type == "executable":
                exec_cmd = f'"{executable}"'

            bat_content = (
                f'@echo off\n'
                f'REM SILENT: {str(silent).lower()}\n'
                f'cd /d "{program_dir}"\n'
                f'{exec_cmd}\n' # type: ignore
            )

            with open(bat_path, "w", encoding="utf-8") as f:
                f.write(bat_content)

            message = "Program set to persistent across startups."

        else:

            if bat_path.exists():
                bat_path.unlink()

            message = "Program removed from startup persistence."

        # --------------------------------------------------
        # 11. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": message,
            "repo": repo,
            "persistent": make_persistent,
            "startup_file": str(bat_path),
            "silent": silent
        }

    # ------------------------------------------------------
    # 12. Catch errors
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def mig(new_path):
    # Migrate Programs directory and preserve startup persistence

    global PROGRAMS_DIR

    try:
        # --------------------------------------------------
        # 1. Validate inputs
        # --------------------------------------------------

        if not isinstance(new_path, str) or not new_path.strip():
            return {
                "success": False,
                "error": "Invalid destination path."
            }

        new_path = new_path.strip()
        destination = Path(new_path)

        if not destination.is_absolute():
            return {
                "success": False,
                "error": "Destination path must be absolute."
            }

        # --------------------------------------------------
        # 2. Establish filesystem boundaries
        # --------------------------------------------------

        source_dir = Path(PROGRAMS_DIR).resolve()
        destination_dir = destination.resolve()

        if source_dir == destination_dir:
            return {
                "success": False,
                "error": "Destination is already PROGRAMS_DIR."
            }

        # --------------------------------------------------
        # 3. Check source directory existence
        # --------------------------------------------------

        if not source_dir.exists():

            PROGRAMS_DIR = str(destination_dir)

            return {
                "success": True,
                "message": (
                    "PROGRAMS_DIR updated successfully. "
                    "No existing Programs directory needed to be moved."
                ),
                "previous_directory": str(source_dir),
                "new_directory": PROGRAMS_DIR,
                "moved": False
            }

        if not source_dir.is_dir():
            return {
                "success": False,
                "error": "PROGRAMS_DIR is not a directory."
            }

        # --------------------------------------------------
        # 4. Validate destination
        # --------------------------------------------------

        if destination_dir.exists():
            return {
                "success": False,
                "error": "Destination directory already exists."
            }

        try:
            destination_dir.relative_to(source_dir)

            return {
                "success": False,
                "error": "Destination cannot be inside PROGRAMS_DIR."
            }

        except ValueError:
            pass

        destination_dir.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        if not destination_dir.parent.is_dir():
            return {
                "success": False,
                "error": "Destination parent is not a directory."
            }

        # --------------------------------------------------
        # 5. Identify persistent programs
        # --------------------------------------------------

        persistent_repos = []

        if sys.platform == "win32":

            appdata = os.environ.get("APPDATA")

            if appdata:

                startup_folder = (
                    Path(appdata)
                    / "Microsoft"
                    / "Windows"
                    / "Start Menu"
                    / "Programs"
                    / "Startup"
                )

                for program_dir in source_dir.iterdir():

                    if not program_dir.is_dir():
                        continue

                    repo = program_dir.name

                    if not re.fullmatch(r"[A-Za-z0-9._-]+", repo):
                        continue

                    startup_file = startup_folder / f"{repo}.bat"

                    if startup_file.exists():
                        persistent_repos.append(repo)

        # --------------------------------------------------
        # 6. Remove existing persistence
        # --------------------------------------------------

        disabled_repos = []
        previous_silent_states = {}

        for repo in persistent_repos:

            startup_file = startup_folder / f"{repo}.bat" # type: ignore

            silent_state = True

            try:
                with open(startup_file, "r", encoding="utf-8") as file:

                    for line in file:

                        if line.upper().startswith("REM SILENT:"):

                            value = line.split(":", 1)[1].strip().lower()

                            silent_state = value == "true"

                            break

            except OSError:
                pass

            previous_silent_states[repo] = silent_state

            result = pst(repo, silent_state, False)

            if not result["success"]:

                for previous_repo in disabled_repos:

                    pst(
                        previous_repo,
                        previous_silent_states[previous_repo],
                        True,
                    )

                return {
                    "success": False,
                    "error": (
                        f"Failed to remove startup persistence "
                        f"for '{repo}'. Migration cancelled."
                    ),
                    "details": result
                }

            disabled_repos.append(repo)

        # --------------------------------------------------
        # 7. Move Programs directory
        # --------------------------------------------------

        try:

            shutil.move(
                str(source_dir),
                str(destination_dir)
            )

        except Exception:

            # Restore persistence at the original location
            for repo in disabled_repos:

                pst(
                    repo,
                    previous_silent_states[repo],
                    True
                )

            raise

        # --------------------------------------------------
        # 8. Update absolute executable paths
        # --------------------------------------------------

        PROGRAMS_DIR = str(destination_dir.resolve())

        path_update_errors = []

        for program_dir in destination_dir.iterdir():

            if not program_dir.is_dir():
                continue

            config_path = program_dir / "RUN.txt"

            if not config_path.is_file():
                continue

            try:

                settings = []

                with open(config_path, "r", encoding="utf-8") as config:
                    settings = config.readlines()

                updated_settings = []

                for line in settings:

                    if ":" not in line:
                        updated_settings.append(line)
                        continue

                    key, value = line.split(":", 1)

                    if key.strip().upper() == "PATH":

                        executable = Path(value.strip())

                        if executable.is_absolute():

                            try:
                                relative_path = executable.relative_to(
                                    source_dir / program_dir.name
                                )

                                executable = (
                                    destination_dir
                                    / program_dir.name
                                    / relative_path
                                )

                                line = f"PATH: {executable}\n"

                            except ValueError:
                                pass

                    updated_settings.append(line)

                with open(config_path, "w", encoding="utf-8") as config:
                    config.writelines(updated_settings)

            except (OSError, UnicodeDecodeError) as e:

                path_update_errors.append({
                    "repo": program_dir.name,
                    "error": str(e)
                })

        # --------------------------------------------------
        # 9. Restore startup persistence
        # --------------------------------------------------

        restored_repos = []
        failed_repos = []

        for repo in disabled_repos:

            result = pst(
                repo,
                previous_silent_states[repo],
                True
            )

            if result["success"]:
                restored_repos.append(repo)

            else:
                failed_repos.append({
                    "repo": repo,
                    "details": result
                })

        # --------------------------------------------------
        # 10. Success
        # --------------------------------------------------

        if failed_repos or path_update_errors:

            return {
                "success": False,
                "error": (
                    "Programs directory migrated, but some "
                    "post-migration operations failed."
                ),
                "previous_directory": str(source_dir),
                "new_directory": PROGRAMS_DIR,
                "moved": True,
                "persistence_restored": restored_repos,
                "persistence_failures": failed_repos,
                "path_update_errors": path_update_errors
            }

        return {
            "success": True,
            "message": "Programs directory migrated successfully.",
            "previous_directory": str(source_dir),
            "new_directory": PROGRAMS_DIR,
            "moved": True,
            "persistence_restored": restored_repos
        }

    # --------------------------------------------------
    # 11. Catch errors
    # --------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }

def terminate():
    # Remove persistence, stop every program, and delete the Programs directory

    try:
        # --------------------------------------------------
        # 1. Establish filesystem boundaries
        # --------------------------------------------------

        base_dir = Path(PROGRAMS_DIR).resolve()

        # --------------------------------------------------
        # 2. Check PROGRAMS_DIR existence
        # --------------------------------------------------

        if not base_dir.exists():
            return {
                "success": True,
                "message": "Programs directory does not exist.",
                "deleted": False,
                "deleted_directory": str(base_dir)
            }

        if not base_dir.is_dir():
            return {
                "success": False,
                "error": "PROGRAMS_DIR is not a directory."
            }

        # --------------------------------------------------
        # 3. Validate directory
        # --------------------------------------------------

        base_dir = base_dir.resolve()

        if base_dir == Path(base_dir.anchor):
            return {
                "success": False,
                "error": "Cannot delete a filesystem root directory."
            }

        # --------------------------------------------------
        # 4. Retrieve installed programs
        # --------------------------------------------------

        listing = lst()

        if not listing["success"]:
            return listing

        programs = listing["programs"]

        # --------------------------------------------------
        # 5. Remove startup persistence
        # --------------------------------------------------

        disabled_programs = []
        failed_persistence = []

        for repo in programs:

            result = pst(repo, False, False)

            if result["success"]:

                disabled_programs.append(repo)

            else:

                failed_persistence.append({
                    "repo": repo,
                    "details": result
                })

        # Cancel deletion if persistence removal failed
        if failed_persistence:

            return {
                "success": False,
                "error": (
                    "Some programs could not have their startup "
                    "persistence removed. Deletion cancelled."
                ),
                "persistence_removed": disabled_programs,
                "persistence_failures": failed_persistence
            }

        # --------------------------------------------------
        # 6. Stop all running programs
        # --------------------------------------------------

        stopped_programs = []
        failed_programs = []

        for repo in programs:

            result = stp(repo)

            if result["success"]:

                stopped_programs.append(repo)

            else:

                failed_programs.append({
                    "repo": repo,
                    "details": result
                })

        # Cancel deletion if programs could not be stopped
        if failed_programs:

            return {
                "success": False,
                "error": (
                    "Some programs could not be stopped. "
                    "Deletion cancelled."
                ),
                "persistence_removed": disabled_programs,
                "stopped_programs": stopped_programs,
                "failed_programs": failed_programs
            }

        # --------------------------------------------------
        # 7. Delete Programs directory
        # --------------------------------------------------

        shutil.rmtree(base_dir)

        # --------------------------------------------------
        # 8. Success
        # --------------------------------------------------

        return {
            "success": True,
            "message": (
                "All program persistence removed, programs stopped, "
                "and the Programs directory deleted successfully."
            ),
            "deleted": True,
            "persistence_removed": disabled_programs,
            "stopped_programs": stopped_programs,
            "deleted_directory": str(base_dir)
        }

    # ------------------------------------------------------
    # 9. Catch errors instead of crashing
    # ------------------------------------------------------

    except PermissionError as e:
        return {
            "success": False,
            "error": f"Permission denied: {e}"
        }

    except OSError as e:
        return {
            "success": False,
            "error": f"Filesystem error: {e}"
        }

    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error: {e}"
        }
