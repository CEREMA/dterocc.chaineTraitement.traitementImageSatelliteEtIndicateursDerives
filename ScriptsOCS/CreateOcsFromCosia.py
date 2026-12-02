#!/usr/bin/env python
# -*- coding: utf-8 -*-

#############################################################################################################################################
# Copyright (©) CEREMA/DTerOCC/DT/OSECC  All rights reserved.                                                                               #
#############################################################################################################################################

#############################################################################################################################################
#                                                                                                                                           #
# SCRIPT QUI CREE UNE COUCHE OCS RECLASSEE SUR LA BASE DE LA DONNEE COSIA DE L'IGN                                                          #
#                                                                                                                                           #
#############################################################################################################################################

"""
Nom de l'objet : CreateOcsFromCosia.py
Description :
    Objectif : créé une couche OCS reclassée sur la base de la donnée CoSIA de l'IGN
    Remarque :

-----------------
Outils utilisés :
 -

------------------------------
Historique des modifications :
 - 22/07/2026 : création

-----------------------
A réfléchir / A faire :
 -
"""

# Import des bibliothèques Python
from __future__ import print_function
import os, glob, math, argparse, re, ast
from osgeo import ogr
from Lib_display import bold,red,green,yellow,blue,magenta,cyan,endC,displayIHM
from Lib_file import cleanTempData, deleteDir, removeFile, read7zArchiveStructure
from Lib_log import timeLine
from Lib_operator import getNumberCPU
from Lib_raster import getEmpriseImage, getPixelWidthXYImage
from Lib_vector import getGeomPolygons

# Niveau de debug (variable globale)
debug = 3

########################################################################
# FONCTION createOcsFromCosia()                                        #
########################################################################
def createOcsFromCosia(input_vector, output_raster, reference_raster, cosia_directory = "/mnt/Geomatique/REF_DTER_OCC/IGN/CoSIA", classes_dico = {1:["Bâtiment"], 2:["Zone imperméable", "Piscine", "Sol nu"], 3:["Zone perméable", "Serre"], 4:["Surface eau", "Neige"], 5:["Conifère", "Feuillu", "Broussaille", "Vigne"], 6:["Pelouse", "Culture", "Terre labourée"]}, year = 2026, zone = "FXX", nb_cpus = 30, no_data_value = 0, format_vector = "ESRI Shapefile", path_time_log = "", save_results_intermediate = False, overwrite = True):
    """
    # ROLE :
    #     Créer une couche OCS reclassée sur la base de la donnée CoSIA de l'IGN
    #
    # ENTREES DE LA FONCTION :
    #     input_vector : fichier vecteur d'emprise d'étude en entrée
    #     output_raster : fichier raster d'occupation du sol en sortie
    #     reference_raster : fichier raster de référence pour générer l'OCS
    #     cosia_directory : répertoire des données CoSIA. Par défaut, /mnt/Geomatique/REF_DTER_OCC/IGN/CoSIA
    #     classes_dico : dictionnaire de correspondance entre les classes CoSIA en entrée et les classes OCS en sortie
    #     year : millésime (ou plus proche millésime) des données CoSIA à utiliser. Par défaut, 2026
    #     zone : définition du territoire d'étude. Par défaut, FXX
    #     nb_cpus : nombre de CPU pour les traitements parallèles. Par défaut, 30
    #     no_data_value : valeur NoData des pixels des fichiers raster. Par défaut : 0
    #     format_vector : format des fichiers vecteur. Par défaut : ESRI Shapefile
    #     path_time_log : fichier log de sortie, par défaut vide
    #     save_results_intermediate : conserver les fichiers temporaires, par défaut = False
    #     overwrite : écraser si un fichier existant a le même nom qu'un fichier de sortie, par défaut = True
    #
    # SORTIES DE LA FONCTION :
    #     N.A.
    """
    if debug >= 3:
        print(bold + green + "Créer une couche OCS reclassée sur la base de la donnée CoSIA de l'IGN - Variables dans la fonction :" + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "input_vector : " + str(input_vector) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "output_raster : " + str(output_raster) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "reference_raster : " + str(reference_raster) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "cosia_directory : " + str(cosia_directory) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "classes_dico : " + str(classes_dico) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "year : " + str(year) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "zone : " + str(zone) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "nb_cpus : " + str(nb_cpus) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "no_data_value : " + str(no_data_value) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "format_vector : " + str(format_vector) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)
        print(cyan + "    createOcsFromCosia() : " + endC + "overwrite : " + str(overwrite) + endC)

    # Définition des constantes
    TEMP_SUFFIX = "_temp"
    EXTENSION_ARCHIVE = ".7z"
    EXTENSION_GPKG = ".gpkg"
    EXTENSION_SHP = ".shp"
    EXTENSION_TIF = ".tif"
    FORMAT_SHP = "'ESRI Shapefile'"
    COSIA_CLASS_FIELD = "classe"
    OCS_CLASS_FIELD = "OCS_6cl"
    CODAGE = "Byte"
    BDT_THEME = "ADMINISTRATIF"
    BDT_CLASS = "departement"
    BDT_FIELD = "INSEE_DEP"
    TILE_SIZE_M = 10000
    TILE_SIZE_KM = 10

    # Mise à jour du log
    starting_event = "createOcsFromCosia() : Début du traitement : "
    timeLine(path_time_log, starting_event)

    print(cyan + "createOcsFromCosia() : " + bold + green + "DEBUT DES TRAITEMENTS" + endC)

    # Définition des variables "basename"
    output_raster_basename = os.path.basename(os.path.splitext(output_raster)[0])
    output_raster_dirname = os.path.dirname(output_raster)

    # Définition des variables temp
    temp_directory = output_raster_dirname + os.sep + output_raster_basename + TEMP_SUFFIX
    temp_bdt = temp_directory + os.sep + BDT_THEME + os.sep + BDT_CLASS.upper() + EXTENSION_SHP
    temp_vector = temp_directory + os.sep + output_raster_basename + EXTENSION_GPKG
    temp_raster = temp_directory + os.sep + output_raster_basename + EXTENSION_TIF

    # Nettoyage des traitements précédents
    if overwrite:
        if debug >= 3:
            print(cyan + "createOcsFromCosia() : " + endC + "Nettoyage des traitements précédents." + endC)
        removeFile(output_raster)
        cleanTempData(temp_directory)
    else:
        if os.path.exists(output_raster):
            print(cyan + "createOcsFromCosia() : " + bold + yellow + "Le fichier de sortie existe déjà et ne sera pas regénéré." + endC)
            exit(0)

    ####################################################################

    ###########
    # Etape 0 # Préparation des traitements
    ###########

    # Test existence du fichier vecteur d'emprise
    if not os.path.isfile(input_vector):
        raise NameError(cyan + "createOcsFromCosia() : " + bold + red + f"Error: Input vector file {input_vector} not exists!" + endC)

    # Gestion des variables du fichier vecteur d'emprise
    geometry_list = getGeomPolygons(input_vector, col=None, value=None, format_vector=format_vector)
    if len(geometry_list) == 0:
        raise NameError(cyan + "createOcsFromCosia() : " + bold + red + f"Error: There are no geometry in the input vector file {input_vector}!" + endC)
    elif len(geometry_list) > 1:
        raise NameError(cyan + "createOcsFromCosia() : " + bold + red + f"Error: There are more than one geometry in the input vector file {input_vector} ({len(geometry_list)} geometries)!" + endC)
    else:
        geometry_roi = geometry_list[0]

    # Test existence du fichier raster de référence
    if not os.path.isfile(reference_raster):
        raise NameError(cyan + "createOcsFromCosia() : " + bold + red + f"Error: Input raster file {reference_raster} not exists!" + endC)

    # Gestion des variables du fichier raster de référence
    xmin_img, xmax_img, ymin_img, ymax_img = getEmpriseImage(reference_raster)
    pixel_width, pixel_height = getPixelWidthXYImage(reference_raster)

    # Test existence du répertoire CoSIA d'entrée
    if not os.path.isdir(cosia_directory):
        raise NameError(cyan + "createOcsFromCosia() : " + bold + red + f"Error: Input CoSIA directory {cosia_directory} is empty!" + endC)

    # ~ # Gestion des CPUs pour le traitement parallèle
    # ~ sys_cpus = getNumberCPU()
    # ~ if nb_cpus = sys_cpus = 0:
        # ~ raise NameError(cyan + "createOcsFromCosia() : " + bold + red + f"Error: Input CoSIA directory {cosia_directory} is empty!" + endC)
    # ~ if nb_cpus > sys_cpus:
        # ~ if debug >= 1:
            # ~ print(cyan + "createOcsFromCosia() : " + bold + yellow + f"Le nombre de threads demandés ({nb_cpus}) est supérieur au nombre de CPUs disponibles ({sys_cpus}). Il sera donc réduit." + endC)
        # ~ nb_cpus = sys_cpus

    ####################################################################

    ###############################################################################
    ### Gestion des départements et dalles 10 km intersectant l'emprise d'étude ###
    ###############################################################################

    if debug >= 2:
        print(cyan + "createOcsFromCosia() : " + bold + green + "ETAPE 1/3 - Début de la gestion des dalles CoSIA 10 km des départements intersectant la zone d'étude." + endC)

    # Gestion des départements BD TOPO
    dpts_dico = {}
    bdt_year = 2020 if year < 2020 else 2025 if year > 2025 else year
    os.system(f"python -m ExportBdTopoFromPostgres -in {input_vector} -out {temp_directory} -buf -1 -year {bdt_year} -zone {zone} -classes {BDT_CLASS} -vef {FORMAT_SHP} -vee {EXTENSION_SHP} -debug 0")
    datasource = ogr.Open(temp_bdt)
    layer = datasource.GetLayer()
    for feature in layer:
        dpt = "D" + str(feature.GetField(BDT_FIELD)).zfill(3)
        envelope = feature.GetGeometryRef().GetEnvelope()
        dpts_dico[dpt] = envelope
    datasource.Destroy()

    # Gestion des dalles CoSIA
    tiles_dpt_roi_dico = {}
    for dpt, envelope in dpts_dico.items():
        xmin_dpt, xmax_dpt, ymin_dpt, ymax_dpt = math.floor(envelope[0] / TILE_SIZE_M), math.ceil(envelope[1] / TILE_SIZE_M), math.floor(envelope[2] / TILE_SIZE_M), math.ceil(envelope[3] / TILE_SIZE_M)
        tiles_list = []
        for x in range(xmin_dpt, xmax_dpt, 1):
            for y in range(ymin_dpt, ymax_dpt, 1):
                xmin_tile, xmax_tile, ymin_tile, ymax_tile = x * TILE_SIZE_M, ((x + 1) * TILE_SIZE_M), y * TILE_SIZE_M, ((y + 1) * TILE_SIZE_M)
                geometry_tile = ogr.CreateGeometryFromWkt(f"POLYGON (({xmin_tile} {ymax_tile}, {xmax_tile} {ymax_tile}, {xmax_tile} {ymin_tile}, {xmin_tile} {ymin_tile}, {xmin_tile} {ymax_tile}))")
                if geometry_tile.Intersects(geometry_roi):
                    tiles_list.append([int((xmin_tile / TILE_SIZE_M) * TILE_SIZE_KM), int((ymax_tile / TILE_SIZE_M) * TILE_SIZE_KM)])
        tiles_dpt_roi_dico[dpt] = tiles_list

    if debug >= 2:
        print(cyan + "createOcsFromCosia() : " + bold + green + "ETAPE 1/3 - Fin de la gestion des dalles CoSIA 10 km des départements intersectant la zone d'étude." + endC)

    ##################################################################
    ### Extraction des dalles 10 km intersectant l'emprise d'étude ###
    ##################################################################

    if debug >= 2:
        print(cyan + "createOcsFromCosia() : " + bold + green + "ETAPE 2/3 - Début de l'extraction des dalles 10 km intersectant l'emprise d'étude." + endC)

    # Récupération des archives et export des dalles
    for code_dpt, tiles_list in tiles_dpt_roi_dico.items():
        cosia_files_list = [zip_file for zip_file in glob.glob(cosia_directory + os.sep + code_dpt + os.sep + "*" + os.sep + "*" + EXTENSION_ARCHIVE)]
        if len(cosia_files_list) == 0:
            raise NameError(bold + red + f"Error: There are no CoSIA archive to treat for the department {code_dpt}!")
        elif len(cosia_files_list) == 1:
            cosia_zip_file = cosia_files_list[0]
        else:
            cosia_year_list = [int(cosia_file.split(os.sep)[-2]) for cosia_file in cosia_files_list]
            cosia_year = min(cosia_year_list, key = lambda i: abs(i - year))
            cosia_zip_file = [zip_file for zip_file in cosia_files_list if str(cosia_year) in zip_file][0]
        cosia_zip_file_structure = read7zArchiveStructure(cosia_zip_file)

        # Extraction des dalles CoSIA intersectant la commune
        for tile in tiles_list:
            tile_basename = code_dpt + "_" + str(cosia_year) + "_" + str(tile[0]) + "_" + str(tile[1]) + "_vecto" + EXTENSION_GPKG
            input_tile = cosia_zip_file_structure[0] + os.sep + tile_basename
            output_tile = temp_directory + os.sep + tile_basename
            if not os.path.exists(output_tile):
                command = f"7z e -aos {cosia_zip_file} -o{temp_directory} {input_tile}"
                if debug < 4:
                    command += " > /tmp/tmp"
                os.system(command)

    if debug >= 2:
        print(cyan + "createOcsFromCosia() : " + bold + green + "ETAPE 2/3 - Fin de l'extraction des dalles 10 km intersectant l'emprise d'étude." + endC)

    #########################################
    ### Génération du raster OCS reclassé ###
    #########################################

    if debug >= 2:
        print(cyan + "createOcsFromCosia() : " + bold + green + "ETAPE 3/3 - Début de la génération du raster OCS reclassé." + endC)

    # Assemblage des dalles
    os.system(f"ogrmerge.py -single -o {temp_vector} -nln {output_raster_basename} {temp_directory}{os.sep}*{EXTENSION_GPKG}")

    # Réattribution des classes OCS
    cosia_query = "CASE"
    for label, classes_list in classes_dico.items():
        classes_list_to_str = "', '".join(classes_list)
        cosia_query += f" WHEN {COSIA_CLASS_FIELD} IN ('{classes_list_to_str}') THEN {str(label)}"
    cosia_query += f" ELSE {no_data_value} END"
    os.system(f"ogrinfo {temp_vector} -sql 'ALTER TABLE {output_raster_basename} ADD {OCS_CLASS_FIELD} INTEGER;'")
    os.system(f"ogrinfo {temp_vector} -dialect sqlite -sql \"UPDATE {output_raster_basename} SET {OCS_CLASS_FIELD} = {cosia_query};\"")

    # Rastérisation
    os.system(f"gdal_rasterize -a {OCS_CLASS_FIELD} -a_nodata {no_data_value} -te {xmin_img} {ymin_img} {xmax_img} {ymax_img} -tr {pixel_width} {pixel_height} -ot {CODAGE} {temp_vector} {temp_raster}")

    # Redécoupage
    os.system(f"gdalwarp -te {xmin_img} {ymin_img} {xmax_img} {ymax_img} -tr {pixel_width} {pixel_height} -dstnodata {no_data_value} -cutline {input_vector} {temp_raster} {output_raster}")

    if debug >= 2:
        print(cyan + "createOcsFromCosia() : " + bold + green + "ETAPE 3/3 - Fin de la génération du raster OCS reclassé." + endC)

    ####################################################################

    # Suppression des fichiers temporaires
    if not save_results_intermediate:
        if debug >= 3:
            print(cyan + "createOcsFromCosia() : " + endC + "Suppression des fichiers temporaires." + endC)
        deleteDir(temp_directory)

    print(cyan + "createOcsFromCosia() : " + bold + green + "FIN DES TRAITEMENTS" + endC)

    # Mise à jour du log
    ending_event = "createOcsFromCosia() : Fin du traitement : "
    timeLine(path_time_log, ending_event)

    return 0

#############################################################################################################################
################################################## Mise en place du parser ##################################################
#############################################################################################################################

def main(gui=False):
    parser = argparse.ArgumentParser(prog = "CreateOcsFromCosia", description = "\
    Créer une couche OCS reclassée sur la base de la donnée CoSIA de l'IGN. \n\
    Exemple : python -m CreateOcsFromCosia -in /mnt/RAM_disk/emprise_etude.shp \n\
                                           -out /mnt/RAM_disk/OCS_CoSIA.tif \n\
                                           -ref /mnt/RAM_disk/reference.tif")

    parser.add_argument("-in", "--input_vector", default="", type=str, required=True, help="Input vector file.")
    parser.add_argument("-out", "--output_raster", default="", type=str, required=True, help="Output raster file.")
    parser.add_argument("-ref", "--reference_raster", default="", type=str, required=True, help="Reference raster file.")
    parser.add_argument("-dir", "--cosia_directory", default="/mnt/Geomatique/REF_DTER_OCC/IGN/CoSIA", type=str, required=False, help="CoSIA data directory. Default: /mnt/Geomatique/REF_DTER_OCC/IGN/CoSIA.")
    parser.add_argument("-classes_dico", "--classes_dico", default="1:['Bâtiment'] 2:['Zone imperméable', 'Piscine', 'Sol nu'] 3:['Zone perméable', 'Serre'] 4:['Surface eau', 'Neige'] 5:['Conifère', 'Feuillu', 'Broussaille', 'Vigne'] 6:['Pelouse', 'Culture', 'Terre labourée']", type=str, nargs="+", required=False, help="Mapping dictionary between the input CoSIA classes and the output LC classes. Format: LC_label1:['CoSIA_class1'] LC_label2:['CoSIA_class2','CoSIA_class3']. Example (and default): 1:['Bâtiment'] 2:['Zone imperméable', 'Piscine', 'Sol nu'] 3:['Zone perméable', 'Serre'] 4:['Surface eau', 'Neige'] 5:['Conifère', 'Feuillu', 'Broussaille', 'Vigne'] 6:['Pelouse', 'Culture', 'Terre labourée']")
    parser.add_argument('-year', '--year', choices=range(2000,2050), default=2026, type=int, required=False, help="Year to be treated to produce LC with CoSIA. Default: 2026.")
    parser.add_argument('-zone', '--zone', choices=["FXX","GLP","MTQ","GUF","REU","MYT","SPM","BLM","MAF"], default="FXX", type=str, required=False, help="Zone to be treated to produce LC with CoSIA. Default: FXX.")
    parser.add_argument('-cpus','--nb_cpus', default=30, type=int, required=False, help="Number of CPUs for parallel processing. Default: 30.")
    parser.add_argument("-ndv", "--no_data_value", default=0, type=int, required=False, help="Value of the NoData pixels. Default: 0.")
    parser.add_argument("-vef", "--format_vector", default="ESRI Shapefile", type=str, required=False, help="Format of vector files. Default: ESRI Shapefile.")
    parser.add_argument("-log", "--path_time_log", default="", type=str, required=False, help="Option: Name of log. Default, no log file.")
    parser.add_argument("-sav", "--save_results_intermediate", action="store_true", default=False, required=False, help="Option: Save intermediate result after the process. Default, False.")
    parser.add_argument("-now", "--overwrite", action="store_false", default=True, required=False, help="Option: Overwrite files with same names. Default, True.")
    parser.add_argument("-debug", "--debug", default=3, type=int, required=False, help="Option: Value of level debug trace. Default, 3.")
    args = displayIHM(gui, parser)

    # Récupération du fichier d'entrée
    if args.input_vector != None:
        input_vector = args.input_vector
        if not os.path.isfile(input_vector):
            raise NameError(cyan + "CreateOcsFromCosia: " + bold + red  + f"File {input_vector} not exists (input_vector)." + endC)

    # Récupération du fichier de sortie
    if args.output_raster != None:
        output_raster = args.output_raster

    # Récupération du fichier de référence
    if args.reference_raster != None:
        reference_raster = args.reference_raster
        if not os.path.isfile(reference_raster):
            raise NameError(cyan + "CreateOcsFromCosia: " + bold + red  + f"File {reference_raster} not exists (reference_raster)." + endC)

    # Récupération du répertoire CoSIA
    if args.cosia_directory != None:
        cosia_directory = args.cosia_directory
        if not os.path.isdir(cosia_directory):
            raise NameError(cyan + "CreateOcsFromCosia: " + bold + red  + f"Directory {cosia_directory} not exists (cosia_directory)." + endC)

    # Récupération des paramètres spécifiques
    if args.classes_dico != None:
        classes_dico = ast.literal_eval("{" + re.sub(r"\]\s+(?=\d+:)", "], ", args.classes_dico) + "}")

    if args.year != None:
        year = args.year
    if args.zone != None:
        zone = args.zone
    if args.nb_cpus != None:
        nb_cpus = args.nb_cpus

    # Récupération des paramètres fichiers
    if args.no_data_value != None:
        no_data_value = args.no_data_value
    if args.format_vector != None:
        format_vector = args.format_vector

    # Récupération des paramètres généraux
    if args.path_time_log != None:
        path_time_log = args.path_time_log
    if args.save_results_intermediate != None:
        save_results_intermediate = args.save_results_intermediate
    if args.overwrite != None:
        overwrite = args.overwrite
    if args.debug != None:
        global debug
        debug = args.debug

    if os.path.isfile(output_raster) and not overwrite:
        raise NameError(cyan + "CreateOcsFromCosia: " + bold + red  + f"File {output_raster} already exists, and overwrite is not activated." + endC)

    if debug >= 3:
        print(bold + green + "Créer une couche OCS reclassée sur la base de la donnée CoSIA de l'IGN - Variables dans le parser :" + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "input_vector : " + str(input_vector) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "output_raster : " + str(output_raster) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "reference_raster : " + str(reference_raster) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "cosia_directory : " + str(cosia_directory) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "classes_dico : " + str(classes_dico) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "year : " + str(year) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "zone : " + str(zone) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "nb_cpus : " + str(nb_cpus) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "no_data_value : " + str(no_data_value) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "format_vector : " + str(format_vector) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "overwrite : " + str(overwrite) + endC)
        print(cyan + "    CreateOcsFromCosia : " + endC + "debug : " + str(debug) + endC)

    # EXECUTION DE LA FONCTION
    createOcsFromCosia(input_vector, output_raster, reference_raster, cosia_directory, classes_dico, year, zone, nb_cpus, no_data_value, format_vector, path_time_log, save_results_intermediate, overwrite)

if __name__ == "__main__":
    main(gui=False)

